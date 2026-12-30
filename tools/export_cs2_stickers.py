# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Command line entry: the exporter ships in the add-on (Create Library button)."""
import os
import runpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
runpy.run_path(os.path.join(ROOT, "cs_sticker", "export_cs2_stickers.py"), run_name="__main__")
