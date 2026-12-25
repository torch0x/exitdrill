"""Thin script wrapper delegating to the installed ``exitdrill`` CLI entry point."""

from exitdrill.cli import format_liquidity_report, main

__all__ = ["format_liquidity_report", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
