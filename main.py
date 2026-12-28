"""Sandbox entrypoint for predicted-crypto-week-02 (Python 3.13, stdlib only).

Copies PREDICTED.json from the repository root (/bot) to /output/PREDICTED.json.
The live bot is bot.py and runs on the entrant's own infrastructure; this sandbox
runs offline with env_secrets: false.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    if not src.is_file():
        print(f"PREDICTED.json not found at {src}; bind the agent first", file=sys.stderr)
        return 1
    try:
        doc = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"PREDICTED.json at {src} is not valid JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(doc, dict) or not doc.get("handle"):
        print(f"PREDICTED.json at {src} must be an object with a handle", file=sys.stderr)
        return 1
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    except OSError as exc:
        print(f"PREDICTED.json could not be copied from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    print(f"copied PREDICTED.json for handle {doc['handle']} to {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
