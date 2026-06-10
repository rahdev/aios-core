#!/usr/bin/env python3
"""CLI wrapper for idempotent TOS fill import into the Excel journal."""

from adapters.broker.tos.import_to_excel import main

if __name__ == "__main__":
    main()
