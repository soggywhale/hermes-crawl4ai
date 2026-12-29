"""Tool handlers for the crawl4ai toolset (sidecar architecture).

crawl4ai pins snowballstemmer~=2.2 while Hermes core pins ==3.2.1 on
Python 3.14, so crawl4ai cannot live in Hermes' shared environment. Instead
this module shells out to bridge.py inside a dedicated crawl4ai venv:

    CRAWL4AI_VENV  path to a venv containing crawl4ai (default: auto-detect
                   ~/.hermes/crawl4ai-venv, then `crawl4ai` on PATH)

The bridge runs the crawl and prints one JSON result on stdout; library
logging goes to stderr and is captured for error reporting only.

This project uses Crawl4AI (https://github.com/unclecode/crawl4ai) for web
data extraction.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent
BRIDGE = PLUGIN_DIR / "bridge.py"
DEFAULT_VENV_CANDIDATES = (
    Path.home() / ".hermes" / "crawl4ai-venv",
)
SUBPROCESS_TIMEOUT = 300  # hard cap; the bridge has its own per-crawl timeouts


def _find_python() -> str | None:
    """Locate a python that can import crawl4ai."""
    env_venv = os.getenv("CRAWL4AI_VENV", "").strip()
    candidates = []
    if env_venv:
        candidates.append(Path(env_venv) / "bin" / "python")
    candidates.extend(str(p / "bin" / "python") for p in DEFAULT_VENV_CANDIDATES)
    for cand in candidates:
        p = Path(cand)
        if p.exists():
            return str(p)
    # last resort: a crawl4ai on PATH (e.g. user installed it into their env)
    found = shutil.which("crawl4ai")
    if found:
        # derive the venv python from the console-script's shebang
        try:
            shebang = Path(found).read_text(errors="ignore").splitlines()[0]
            if shebang.startswith("#!"):
                parts = shebang.split()
                for i, part in enumerate(parts):
                    if "python" in part and i + 1 < len(parts):
                        return parts[i + 1]
                    if "python" in part:
                        return part
        except OSError:
            pass
    return None


def check_available() -> bool:
    """Only expose the tools when a crawl4ai venv can be found."""
    return _find_python() is not None and BRIDGE.exists()


def _run_bridge(tool: str, args: dict) -> dict:
    python = _find_python()
    if python is None:
        return {
            "success": False,
            "error": "crawl4ai venv not found. Create one: "
                     "uv venv ~/.hermes/crawl4ai-venv && "
                     "~/.hermes/crawl4ai-venv/bin/python -m pip install crawl4ai && "
                     "~/.hermes/crawl4ai-venv/bin/crawl4ai-setup  "
                     "(or set CRAWL4AI_VENV to an existing crawl4ai venv)",
        }

    payload = json.dumps({"tool": tool, "args": args})
    try:
        proc = subprocess.run(
            [python, str(BRIDGE)],
            input=payload,
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT,
            env={**os.environ, "CRAWL4AI_NO_CLOUD_NOTICE": "1"},
        )
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"crawl4ai bridge timed out after {SUBPROCESS_TIMEOUT}s"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"{type(exc).__name__}: {exc}"}

    stdout = (proc.stdout or "").strip()
    if not stdout:
        err_tail = (proc.stderr or "").strip().splitlines()[-3:]
        return {
            "success": False,
            "error": f"crawl4ai bridge produced no output (exit {proc.returncode}): "
                     + " | ".join(err_tail) if err_tail else f"exit {proc.returncode}",
        }
    try:
        return json.loads(stdout.splitlines()[-1])
    except json.JSONDecodeError:
        return {"success": False, "error": f"bridge returned non-JSON: {stdout[:300]}"}


def handle_crawl_url(args: dict, **kwargs) -> str:
    return json.dumps(_run_bridge("crawl_url", args), ensure_ascii=False)


def handle_extract_json(args: dict, **kwargs) -> str:
    return json.dumps(_run_bridge("extract_json", args), ensure_ascii=False)


def handle_crawl_batch(args: dict, **kwargs) -> str:
    return json.dumps(_run_bridge("crawl_batch", args), ensure_ascii=False)


def handle_cli(args=None, **kwargs) -> int:
    """`hermes crawl4ai` — check the backend installation.

    Receives an argparse.Namespace from the CLI dispatcher; prints the report
    and returns the process exit code (0 = backend healthy).
    """
    python = _find_python()
    lines = []
    if python is None:
        print(
            "No crawl4ai venv found.\n"
            "Set up the sidecar once:\n"
            "  uv venv ~/.hermes/crawl4ai-venv\n"
            "  uv pip install --python ~/.hermes/crawl4ai-venv/bin/python crawl4ai\n"
            "  ~/.hermes/crawl4ai-venv/bin/crawl4ai-setup\n"
            "Or point Hermes at an existing one: CRAWL4AI_VENV=/path/to/venv"
        )
        return 1
    lines.append(f"Bridge python: {python}")
    probe = subprocess.run(
        [python, "-c",
         "from crawl4ai.__version__ import __version__; print(__version__)"],
        capture_output=True, text=True, timeout=30,
    )
    ok = probe.returncode == 0
    if ok:
        lines.append(f"crawl4ai {probe.stdout.strip()} importable in the sidecar venv.")
    else:
        lines.append(
            "crawl4ai NOT importable in that venv. Install it:\n"
            f"  {python} -m pip install crawl4ai && {Path(python).parent}/crawl4ai-setup"
        )
    lines.append("Tools: crawl_url, extract_json, crawl_batch (toolset: crawl4ai)")
    print("\n".join(lines))
    return 0 if ok else 1