"""Run inside the actual Celery image: python scripts/check_worker_runtime.py.

Read-only checks. No provider calls, credentials, or database mutations.
"""
import importlib
import inspect
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check():
    result = {"python": sys.version.split()[0], "modules": {}}
    for name in ("celery", "httpx", "bs4", "trafilatura", "crawl4ai", "playwright.sync_api", "app.workers.tasks"):
        try:
            importlib.import_module(name)
            result["modules"][name] = "AVAILABLE"
        except Exception as exc:
            result["modules"][name] = type(exc).__name__
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            result["chromium_installed"] = Path(pw.chromium.executable_path).is_file()
            if result["chromium_installed"]:
                browser = pw.chromium.launch(headless=True)
                result["chromium_launch"] = "PASSED"
                browser.close()
    except Exception as exc:
        result["chromium_launch"] = type(exc).__name__
    from app.services.agents.a1_website import run_a1_website_investigator
    result["a1_accepts_budget"] = "budget" in inspect.signature(run_a1_website_investigator).parameters
    return result


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
