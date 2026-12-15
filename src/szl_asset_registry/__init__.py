"""Packaged snapshot of the SZL asset registry's legacy source-hint map.

The data file is the committed asset_map.json of the szl-asset-registry
repository. Its entries are legacy discovery hints for Hugging Face assets;
they are not producer provenance, and this package does not query Hugging Face
or GitHub. See the repository README for the scope and evidence boundary.
"""
from __future__ import annotations

import json
from pathlib import Path

__version__ = "0.1.0"
__all__ = ["__version__", "asset_map_path", "load_asset_map"]


def asset_map_path() -> Path:
    """Path of the packaged asset_map.json (the repository root copy in a checkout)."""
    here = Path(__file__).resolve().parent
    for candidate in (here / "asset_map.json", here.parents[1] / "asset_map.json"):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("asset_map.json is not available in this installation")


def load_asset_map() -> dict:
    """Return the parsed asset_map.json."""
    with asset_map_path().open("r", encoding="utf-8") as handle:
        return json.load(handle)
