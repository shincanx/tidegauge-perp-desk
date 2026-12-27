"""Tidegauge Perp Desk sandbox entrypoint (predicted-perps-week-01).

The make.fun sandbox is network-isolated and secret-free, so this program
does exactly one deterministic job: copy the bind-by-receipt file that sits
beside it in the repository (PREDICTED.json, resolved through __file__ so
the working directory never matters) into the grader output directory.
It writes PREDICTED.json there, plus entry.txt carrying the identical
bytes, and nothing else. Running it twice produces byte-identical output,
which the harness verifies. All live trading lives in bot.py and runs on
the entrant's own machine against predicted.gg; no key, price feed, or
network call ever enters this sandbox path.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    here = Path(__file__).resolve().parent
    src = here / "PREDICTED.json"
    if not src.is_file():
        # The harness may mount the repo at /bot; fall back to that layout.
        alt = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot")) / "PREDICTED.json"
        if alt.is_file():
            src = alt
        else:
            print(f"PREDICTED.json not found beside main.py ({here})", file=sys.stderr)
            return 1
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = src.read_bytes()
    (out_dir / "PREDICTED.json").write_bytes(payload)
    (out_dir / "entry.txt").write_bytes(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
