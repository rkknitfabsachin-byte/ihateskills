"""Allow `python -m sf` when the installed console script is not on PATH."""

from .cli import main

raise SystemExit(main())
