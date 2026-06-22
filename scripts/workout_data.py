#!/usr/bin/env python3

from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = REPO_ROOT / "src"
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) in sys.path:
    sys.path.remove(str(SCRIPT_DIR))
if str(SRC_PATH) not in sys.path:
    sys.path.insert(0, str(SRC_PATH))

from workout_data.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
