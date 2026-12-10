#!/usr/bin/env python3
"""Fetch one URL and print its extracted text, passages, scan and signals as JSON.

python tools/fetch.py https://example.org/article
python tools/fetch.py https://example.org/article --text      # include the full text
python tools/fetch.py https://example.org/article --max-bytes 2000000 --no-robots

Running this script is a person's decision to use the network for one URL. The SSRF guard
and every limit apply; there is no switch to reach local or private addresses. Exit code 0
on success, 2 when the URL could not be fetched (the error is printed as JSON).
"""

from __future__ import annotations

import argparse
import json
import sys

from aiwebkit import (
    AIWebKitError,
    FetchLimits,
    FetchPolicy,
    extract,
    fetch,
    scan_untrusted,
    source_signals,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("url")
    ap.add_argument("--max-bytes", type=int, default=FetchLimits().max_bytes)
    ap.add_argument("--no-robots", action="store_true", help="do not check robots.txt (reported)")
    ap.add_argument("--text", action="store_true", help="include the full text and blocks")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Arabic text on any console
    try:
        page = fetch(
            a.url,
            limits=FetchLimits(max_bytes=a.max_bytes),
            policy=FetchPolicy(respect_robots=not a.no_robots),
        )
    except AIWebKitError as exc:
        print(json.dumps({"error": exc.to_dict()}, ensure_ascii=False, indent=2))
        return 2
    doc = extract(page)
    scan = scan_untrusted(doc)
    out = {
        "page": page.to_dict(include_text=False),
        "document": doc.to_dict(include_text=a.text),
        "scan": scan.to_dict(),
        "signals": source_signals(doc, scan=scan).to_dict(),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
