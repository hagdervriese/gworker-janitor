"""Allow `python -m gworker_janitor` execution."""

from __future__ import annotations

import sys

from gworker_janitor.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
