# -*- coding: utf-8 -*-
"""Package entry point so ``python -m crawler`` runs the CLI (mirrors ``crawler.cli``)."""

from __future__ import annotations

from crawler.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
