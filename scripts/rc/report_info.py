#!/usr/bin/env python3
"""Print the release facts a package carries in RC_INFO.json.

Used by ``verify_offline.sh`` so the verification log states which release, contract
revision and per-target build status the archive under test declares. It prints what the
file says and adds nothing: a target recorded as NOT RUN is echoed as NOT RUN.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: report_info.py <RC_INFO.json>", file=sys.stderr)
        return 2
    path = Path(args[0])
    if not path.is_file():
        print(f"report_info.py: missing {path}", file=sys.stderr)
        return 1
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"report_info.py: unreadable {path}: {error}", file=sys.stderr)
        return 1

    print(f"release          {info.get('release', 'unknown')}")
    print(
        "contract         "
        f"{info.get('contract_version', 'unknown')} (revision {info.get('contract_revision', 'unknown')})"
    )
    print(f"product SHA      {info.get('product_sha', 'unknown')}")
    targets = info.get("targets") or {}
    for target, status in targets.items():
        print(f"target           {target}: {status}")
    if not targets:
        print("target           (not recorded by the package builders)")
    print(f"upgrade policy   {info.get('upgrade_policy', 'unknown')}")
    evidence = info.get("smoke_evidence")
    print(f"smoke evidence   {evidence or 'none supplied at build time'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
