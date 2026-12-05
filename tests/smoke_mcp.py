"""Compatibility entry point for the packaged MCP self-test."""
from sf.selftest import main


if __name__ == "__main__":
    raise SystemExit(main())
