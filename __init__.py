"""hermes-crawl4ai: Crawl4AI (LLM-ready web crawler & scraper) for Hermes Agent.

Provides the crawl4ai toolset: crawl_url (clean markdown + optional screenshot/pdf
of a single page), extract_json (CSS/XPath-schema structured extraction), and
crawl_batch (many URLs at once with the memory-adaptive dispatcher).

Runs crawl4ai in a dedicated sidecar venv via bridge.py (subprocess, JSON over
stdio) — never inside Hermes' environment, because crawl4ai pins
snowballstemmer~=2.2 while Hermes core pins ==3.2.1 on Python 3.14. See
AGENTS.md for the architecture. Set CRAWL4AI_VENV to point at a non-default
venv; without it, ~/.hermes/crawl4ai-venv and then `crawl4ai` on PATH are probed.

This project uses Crawl4AI (https://github.com/unclecode/crawl4ai) for web
data extraction.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

TOOLSET = "crawl4ai"


def register(ctx) -> None:
    """Plugin entry point, called by the Hermes plugin loader."""
    from . import crawl4ai_schemas as s
    from . import crawl4ai_tools as t

    tools = (
        (s.CRAWL_URL, t.handle_crawl_url, "🕷️"),
        (s.EXTRACT_JSON, t.handle_extract_json, "🧩"),
        (s.CRAWL_BATCH, t.handle_crawl_batch, "📚"),
    )
    for schema, handler, emoji in tools:
        ctx.register_tool(
            name=schema["name"],
            toolset=TOOLSET,
            schema=schema,
            handler=handler,
            check_fn=t.check_available,
            emoji=emoji,
        )

    def _setup_cli(plugin_parser) -> None:
        """No sub-arguments: the command takes none, so there is nothing to add."""
        plugin_parser.add_argument(
            "check", nargs="?", default=True,
            help="Run the backend check (the only action)",
        )

    ctx.register_cli_command(
        name="crawl4ai",
        help="Check and set up the Crawl4AI crawler backend",
        description="Crawl4AI: verify the crawl4ai sidecar venv and its browser are installed; "
        "guide through crawl4ai-setup when they are not.",
        setup_fn=_setup_cli,
        handler_fn=t.handle_cli,
    )


__all__ = ["register"]