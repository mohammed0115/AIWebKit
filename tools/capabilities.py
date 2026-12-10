#!/usr/bin/env python3
"""Print AIWebKit's capability registry as JSON (nothing is run, nothing is fetched).

python tools/capabilities.py                      # every capability, with availability
python tools/capabilities.py --available          # only those that can run here now
python tools/capabilities.py --tools input_schema # tool definitions for an agent
                                                  # (json_schema, function_parameters, input_schema)
"""

from __future__ import annotations

import argparse
import json
import sys

from aiwebkit import capabilities


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--available", action="store_true", help="only capabilities usable now")
    ap.add_argument("--tools", choices=capabilities.TOOL_FORMATS, default=None)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Arabic text on any console
    if a.tools:
        out = capabilities.export_tools(a.tools, available_only=a.available)
    else:
        out = capabilities.describe_capabilities(available_only=a.available)
    print(json.dumps(out, indent=2, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
