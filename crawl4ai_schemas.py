"""Tool schemas for the crawl4ai toolset."""

CRAWL_URL = {
    "name": "crawl_url",
    "description": (
        "Fetch a URL with Crawl4AI and return clean, LLM-ready markdown: headings, "
        "lists, tables and code blocks preserved, menus/footers/boilerplate pruned, "
        "links turned into a numbered reference list. Renders JavaScript, so it works "
        "on dynamic pages where a plain HTTP fetch fails. Optionally returns a "
        "screenshot or PDF of the page instead of / in addition to markdown. "
        "For structured data from a known page layout, prefer extract_json. "
        "For plain-text endpoints (.md, .txt, .json, APIs) a lighter fetch tool is "
        "faster; use this when the page needs a real browser or clean formatting."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "The URL to crawl (e.g. 'https://example.com/article')",
            },
            "output": {
                "type": "string",
                "enum": ["markdown", "screenshot", "pdf"],
                "description": "What to return. 'markdown' (default) returns the cleaned page as markdown; "
                "'screenshot' and 'pdf' save a file and return its path.",
            },
            "css_selector": {
                "type": "string",
                "description": "Optional CSS selector: only the matched element's content is converted (e.g. 'article', 'main .content').",
            },
            "wait_for": {
                "type": "string",
                "description": "Optional CSS selector to wait for before extracting (dynamic content that loads late).",
            },
            "max_width": {
                "type": "integer",
                "description": "For screenshot/pdf: viewport width in px (default 1280).",
            },
        },
        "required": ["url"],
    },
}

EXTRACT_JSON = {
    "name": "extract_json",
    "description": (
        "Extract structured JSON from a web page using a CSS-selector schema — no LLM "
        "needed. Describe the fields you want as {field_name: css_selector} (or "
        "{field: {css: selector, output_format: ...}} for advanced use) and get typed "
        "JSON back. Good for scraping lists (products, table rows, search results) "
        "where the page layout is known. Use crawl_url first if you don't know the "
        "page structure yet. Supports multiple matches per selector."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "The URL to extract from",
            },
            "schema": {
                "type": "object",
                "description": (
                    "Extraction schema mapping field names to CSS selectors, "
                    "e.g. {\"title\": \"h1\", \"prices\": \"span.price\"}. "
                    "For lists, add \"_base\": \"<repeating element selector>\" (e.g. {\"_base\": \".quote\", \"text\": \".text\"}). "
                    "Advanced per-field form: {\"css\": \"...\", \"type\": \"text|attribute\", \"multiple\": true, \"attribute\": \"href\"}."
                ),
                "additionalProperties": True,
            },
            "many": {
                "type": "boolean",
                "description": "Deprecated/no-op: list vs single is controlled by the schema's _base selector. Kept for compatibility.",
            },
        },
        "required": ["url", "schema"],
    },
}

CRAWL_BATCH = {
    "name": "crawl_batch",
    "description": (
        "Crawl several URLs at once with Crawl4AI's parallel dispatcher and return "
        "each page's markdown (truncated per page). Up to ~20 URLs per call; "
        "concurrency is capped to protect memory. For one page use crawl_url; for "
        "structured fields use extract_json per page."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "urls": {
                "type": "array",
                "items": {"type": "string"},
                "description": "URLs to crawl (max 20)",
            },
            "per_page_limit": {
                "type": "integer",
                "description": "Max markdown characters kept per page (default 8000; the rest is truncated with a marker).",
            },
        },
        "required": ["urls"],
    },
}