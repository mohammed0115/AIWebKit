#!/usr/bin/env python3
"""Search the web with the configured provider and print the results as JSON.

export AIWEBKIT_SEARXNG_URL=http://localhost:8080
python tools/search.py "أسعار الذهب" --language ar --region SD

Needs a provider configured by environment variables (AIWEBKIT_SEARXNG_URL, or
AIWEBKIT_SEARCH_ENDPOINT with AIWEBKIT_SEARCH_API_KEY ...; see docs/USER_GUIDE.md). The key is
never printed. Exit code 2 when no provider is configured or the search failed.
"""

from __future__ import annotations

import argparse
import json
import sys

from aiwebkit import AIWebKitError, search
from aiwebkit.search import SAFE_LEVELS


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("query")
    ap.add_argument("--language", default=None)
    ap.add_argument("--region", default=None)
    ap.add_argument("--max-results", type=int, default=10)
    ap.add_argument("--safe", choices=SAFE_LEVELS, default="moderate")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Arabic text on any console
    try:
        results = search(
            a.query, language=a.language, region=a.region, max_results=a.max_results, safe=a.safe
        )
    except AIWebKitError as exc:
        print(json.dumps({"error": exc.to_dict()}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(results.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
