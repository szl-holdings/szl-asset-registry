"""Smoke test for the thin Python package (src/szl_asset_registry)."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import szl_asset_registry  # noqa: E402


class PackageSmokeTest(unittest.TestCase):
    def test_version_matches_pyproject(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        declared = re.search(r'^version = "([^"]+)"', text, re.M).group(1)
        self.assertEqual(szl_asset_registry.__version__, declared)

    def test_asset_map_loads(self):
        data = szl_asset_registry.load_asset_map()
        self.assertIsInstance(data, dict)
        self.assertIn("assets", data)
        self.assertIsInstance(data["assets"], list)


if __name__ == "__main__":
    unittest.main()
