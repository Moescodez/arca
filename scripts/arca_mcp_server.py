#!/usr/bin/env python3
"""Start Arca's MCP server on stdio. Claude Desktop and Claude Code launch this file."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.arca_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
