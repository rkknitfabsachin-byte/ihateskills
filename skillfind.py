#!/usr/bin/env python
"""SkillFinder entry point.

Usage:
  python skillfind.py index
  python skillfind.py find "audit this repo for security holes"
  python skillfind.py doctor
  python skillfind.py mcp
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sf.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
