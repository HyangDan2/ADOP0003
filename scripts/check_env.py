#!/usr/bin/env python3
"""Report the runtime and package inventory required by ADOP0003 (R1.0)."""

from __future__ import annotations

import importlib
import platform
import shutil
import subprocess
import sys

REQUIRED = [
    "fastapi",
    "pydantic",
    "numpy",
    "pandas",
    "scipy",
    "sklearn",
    "uvicorn",
    "openpyxl",
    "pytest",
    "httpx",
]


def package_version(name: str) -> str:
    module = importlib.import_module(name)
    return getattr(module, "__version__", "unknown")


def node_version(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        for candidate in (
            f"/workspace/.tools/node-v22.20.0-linux-x64/bin/{binary}",
            f"/workspace/.node/node-v20.18.1-linux-x64/bin/{binary}",
        ):
            if shutil.which(candidate) or __import__("pathlib").Path(candidate).exists():
                path = candidate
                break
    if not path:
        return "not found"
    try:
        return subprocess.check_output([path, "--version"], text=True).strip()
    except Exception:  # noqa: BLE001
        return "error"


def main() -> int:
    print(f"python      {platform.python_version()} ({sys.executable})")
    print(f"platform    {platform.platform()}")
    print(f"node        {node_version('node')}")
    print(f"npm         {node_version('npm')}")
    print("")
    missing = []
    for name in REQUIRED:
        try:
            print(f"{name:<12}{package_version(name)}")
        except ModuleNotFoundError:
            missing.append(name)
            print(f"{name:<12}MISSING")
    print("")
    if missing:
        print(f"missing required packages: {', '.join(missing)}")
        return 1
    print("all required Python packages are importable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
