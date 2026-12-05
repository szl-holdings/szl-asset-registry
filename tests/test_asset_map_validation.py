"""Regression tests for the standalone asset-map gate."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.validate import ValidationError, validate_map


VALIDATOR = Path(__file__).resolve().parents[1] / "tools" / "validate.py"


def valid_map():
    return {
        "generated": "2026-12-05",
        "assets": [
            {
                "id": "SZLHOLDINGS/synthetic",
                "type": "models",
                "private": False,
                "family": "other",
                "method": "name",
                "source_repo": "synthetic",
            },
            {
                "id": "SZLHOLDINGS/synthetic",
                "type": "datasets",
                "private": True,
                "family": "corpus-benchmark",
                "method": "unmapped",
                "source_repo": None,
            },
        ],
        "coverage": {"total": 2, "mapped": 1, "unmapped": 1},
        "stats": {"name": 1, "card": 0, "override": 0, "unmapped": 1},
        "unmapped_family_counts": {"corpus-benchmark": 1},
    }


class AssetMapValidationTests(unittest.TestCase):
    def test_valid_cross_kind_identity(self):
        self.assertEqual(
            validate_map(valid_map()), {"total": 2, "mapped": 1, "unmapped": 1}
        )

    def test_duplicate_typed_identity(self):
        doc = valid_map()
        doc["assets"][1]["type"] = "models"
        with self.assertRaisesRegex(ValidationError, "duplicate typed identity"):
            validate_map(doc)

    def test_composite_key_grammar(self):
        doc = valid_map()
        doc["assets"][0]["id"] = "SZLHOLDINGS/bad/id"
        with self.assertRaisesRegex(ValidationError, "identity grammar"):
            validate_map(doc)

    def test_total_count_mismatch(self):
        doc = valid_map()
        doc["coverage"]["total"] = 3
        with self.assertRaisesRegex(ValidationError, "coverage.total"):
            validate_map(doc)

    def test_method_swap_preserving_sum(self):
        doc = valid_map()
        doc["stats"]["name"] = 0
        doc["stats"]["card"] = 1
        with self.assertRaisesRegex(ValidationError, "stats.name"):
            validate_map(doc)

    def test_family_swap_preserving_sum(self):
        doc = valid_map()
        doc["unmapped_family_counts"] = {"other": 1}
        with self.assertRaisesRegex(ValidationError, "family_counts keys"):
            validate_map(doc)

    def test_boolean_count_is_not_integer(self):
        doc = valid_map()
        doc["stats"]["name"] = True
        with self.assertRaisesRegex(ValidationError, "stats.name"):
            validate_map(doc)

    def test_unmapped_source_must_be_null(self):
        doc = valid_map()
        doc["assets"][1]["source_repo"] = "synthetic"
        with self.assertRaisesRegex(ValidationError, "unmapped source"):
            validate_map(doc)

    def test_bad_row_type_fails_closed(self):
        doc = valid_map()
        doc["assets"][0]["family"] = []
        with self.assertRaisesRegex(ValidationError, "family invalid"):
            validate_map(doc)

    def test_missing_privacy_flag(self):
        doc = valid_map()
        del doc["assets"][0]["private"]
        with self.assertRaisesRegex(ValidationError, "private invalid"):
            validate_map(doc)

    def test_blank_mapped_source(self):
        doc = valid_map()
        doc["assets"][0]["source_repo"] = " "
        with self.assertRaisesRegex(ValidationError, "mapped source"):
            validate_map(doc)

    def run_cli(self, raw, optimized):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "asset_map.json").write_text(raw, encoding="utf-8")
            command = [sys.executable, "-B"]
            if optimized:
                command.append("-O")
            command.append(str(VALIDATOR))
            return subprocess.run(
                command, cwd=directory, capture_output=True, text=True, timeout=10
            )

    def test_cli_valid_and_invalid_under_normal_and_optimized_python(self):
        valid = valid_map()
        invalid = copy.deepcopy(valid)
        invalid["assets"][1]["type"] = "models"
        for optimized in (False, True):
            with self.subTest(optimized=optimized):
                passed = self.run_cli(json.dumps(valid), optimized)
                failed = self.run_cli(json.dumps(invalid), optimized)
                self.assertEqual(passed.returncode, 0, passed.stderr)
                self.assertIn("VALIDATE OK", passed.stdout)
                self.assertEqual(failed.returncode, 1)
                self.assertIn("VALIDATE HOLD", failed.stderr)
                self.assertNotIn("VALIDATE OK", failed.stdout)
                self.assertNotIn("SZLHOLDINGS/synthetic", failed.stderr)

    def test_duplicate_json_key_rejected(self):
        raw = json.dumps(valid_map())
        raw = raw.replace('"total": 2', '"total": 999, "total": 2')
        result = self.run_cli(raw, True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate JSON object key", result.stderr)


if __name__ == "__main__":
    unittest.main()
