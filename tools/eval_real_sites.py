#!/usr/bin/env python3
"""Probe real public pages and print a one-line summary of each. Stores nothing.

Opt-in: set ``AIWEBKIT_EVAL_REAL_SITES=1``. Without that flag the script prints a
notice and exits 0, so a CI job that happens to call it does not touch the network.

Respects robots.txt. A site that answers 403 (or any other fetch error) is reported
and not retried. There is no switch to ignore robots.txt or to bypass a block.

    AIWEBKIT_EVAL_REAL_SITES=1 python tools/eval_real_sites.py URL [URL ...]

Columns: url, page_kind, words, passages, date, author, scan risk, finding codes.
"""

from __future__ import annotations

import argparse
import os
import sys

from aiwebkit import AIWebKitError, extract, fetch, scan_untrusted

_FLAG = "AIWEBKIT_EVAL_REAL_SITES"


def probe(url: str) -> dict[str, object]:
    """Fetch one URL (robots.txt honoured) and summarise it. Nothing is written."""
    try:
        page = fetch(url)
    except AIWebKitError as error:
        return {
            "url": url,
            "page_kind": "-",
            "words": "-",
            "passages": "-",
            "date": "-",
            "author": "-",
            "risk": "-",
            "codes": error.code,
            "error": str(error),
        }
    document = extract(page)
    report = scan_untrusted(document)
    codes = ",".join(f"{code}x{count}" for code, count in report.counts().items()) or "-"
    return {
        "url": page.final_url,
        "page_kind": document.page_kind,
        "words": document.word_count,
        "passages": len(document.passages()),
        "date": "yes" if document.published or document.modified else "no",
        "author": "yes" if document.author else "no",
        "risk": report.risk,
        "codes": codes,
        "error": "",
    }


def main(argv: list[str] | None = None) -> int:
    """Print the table, or exit without fetching when the opt-in flag is unset."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("urls", nargs="+", help="absolute http(s) URLs")
    args = parser.parse_args(argv)
    if os.environ.get(_FLAG) != "1":
        print(
            f"{_FLAG} is not 1: nothing was fetched. This probe is opt-in and is not part of CI.",
            file=sys.stderr,
        )
        return 0
    rows = [probe(url) for url in args.urls]
    header = ("kind", "words", "passages", "date", "author", "risk", "codes", "url")
    print("\t".join(header))
    for row in rows:
        fields = ("page_kind", "words", "passages", "date", "author", "risk", "codes", "url")
        print("\t".join(str(row[key]) for key in fields))
        if row["error"]:
            print(f"  error: {row['error']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
