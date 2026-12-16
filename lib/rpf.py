#!/usr/bin/env python3
"""Thin launcher: python3 lib/rpf.py <check> [args]."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from robopreflight.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
