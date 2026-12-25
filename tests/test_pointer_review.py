import copy
import importlib.util
from pathlib import Path
import unittest
import tempfile
import json

path = Path(__file__).resolve().parents[1] / "tools" / "validate_pointer_review.py"
spec = importlib.util.spec_from_file_location("validate_pointer_review", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def fixture():
    return {
        "schema": "szl.pointer-consolidation-review/v1",
        "audience": "OWNER_ONLY_CONTAINS_PRIVATE_METADATA",
        "count": 1,
        "records": [{
            "github_id": "123", "github_repo": "szl-holdings/synthetic-example",
            "head": "a" * 40, "tree_sha": "b" * 40, "archived": False,
            "README_role": "HF_MIRROR_DECLARED", "file_count": 1,
            "role_counts": {"documentation": 1},
            "recommendation": "REVIEW_MODEL_POINTER_FIRST", "mutation_allowed": False,
            "target": {
                "type": "model", "id": "SZLHOLDINGS/synthetic-example",
                "revision_20261224": "c" * 40, "producer_verified": False,
                "operational_readiness": "UNKNOWN", "public_projection_eligible": False,
            },
        }],
    }


class PointerReview(unittest.TestCase):
    def test_synthetic_aggregate_no_identity_or_authority(self):
        result = module.validate(fixture())
        self.assertEqual(result["rows"], 1)
        self.assertFalse(result["archive_authority"])
        self.assertFalse(result["public_projection_authority"])
        self.assertFalse(result["producer_or_runtime_verified"])
        self.assertNotIn("synthetic-example", repr(result))

    def test_row_defects_are_rejected(self):
        for key, value in (
            ("github_id", "0123"), ("github_repo", "other/synthetic-example"),
            ("head", "bad"), ("head", "0" * 40), ("tree_sha", None), ("tree_sha", "0" * 40), ("archived", True),
            ("github_repo", "szl-holdings/.."), ("unexpected", "unknown"),
            ("README_role", "APP_SPACE_DECLARED"), ("file_count", True),
            ("file_count", 2), ("role_counts", {"source": 1}),
            ("role_counts", {"documentation": True}),
            ("mutation_allowed", True), ("recommendation", "ARCHIVE"),
        ):
            with self.subTest(key=key, value=value):
                row = fixture()
                row["records"][0][key] = value
                with self.assertRaises(module.InvalidPlan):
                    module.validate(row)

    def test_target_defects_are_rejected(self):
        for key, value in (
            ("type", "dataset"), ("id", "OTHER/synthetic-example"),
            ("id", "SZLHOLDINGS/other"), ("id", "SZLHOLDINGS/Synthetic-example"),
            ("id", "SZLHOLDINGS/.."), ("revision_20261224", "main"), ("revision_20261224", "0" * 40),
            ("unexpected", 1),
            ("producer_verified", True), ("operational_readiness", "PRODUCTION_VERIFIED"),
            ("public_projection_eligible", True),
        ):
            with self.subTest(key=key):
                row = fixture()
                row["records"][0]["target"][key] = value
                with self.assertRaises(module.InvalidPlan):
                    module.validate(row)

    def test_duplicate_and_count_rejected(self):
        plan = fixture()
        plan["records"].append(copy.deepcopy(plan["records"][0]))
        plan["count"] = 2
        with self.assertRaises(module.InvalidPlan):
            module.validate(plan)
        plan = fixture()
        plan["count"] = 2
        with self.assertRaises(module.InvalidPlan):
            module.validate(plan)

    def test_generic_revision_and_duplicate_key(self):
        plan = fixture()
        target = plan["records"][0]["target"]
        target["revision"] = target.pop("revision_20261224")
        self.assertEqual(module.validate(plan)["rows"], 1)
        target["revision_20261224"] = "d" * 40
        with self.assertRaises(module.InvalidPlan):
            module.validate(plan)
        with self.assertRaises(module.InvalidPlan):
            module.unique_object([("key", 1), ("key", 2)])

    def test_unrelated_roles_counts_and_nonfinite_rejected(self):
        plan = fixture()
        plan["counts"] = {"REVIEW_MODEL_POINTER_FIRST": 1}
        with self.assertRaises(module.InvalidPlan):
            module.validate(plan)
        plan = fixture()
        row = plan["records"][0]
        row.update(recommendation="KEEP_DISTINCT", target=None, README_role="OTHER_SOURCE_REVIEW")
        self.assertEqual(module.validate(plan)["rows"], 1)
        row["role_counts"] = {"source": 2}
        with self.assertRaises(module.InvalidPlan):
            module.validate(plan)
        plan = fixture()
        plan["outside_schema"] = 1
        with self.assertRaises(module.InvalidPlan):
            module.validate(plan)
        with self.assertRaises(module.InvalidPlan):
            module.reject_constant("NaN")

    def test_bounded_loader_invalid_metadata(self):
        plan = fixture()
        plan["as_of"] = "2026-02-30"
        with self.assertRaises(module.InvalidPlan):
            module.validate(plan)
        plan = fixture()
        plan["records"][0]["visibility"] = "maybe"
        with self.assertRaises(module.InvalidPlan):
            module.validate(plan)
        with self.assertRaises(module.InvalidPlan):
            module.bounded_int("1" * 13)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(json.dumps(fixture()))
            self.assertEqual(module.validate(module.load_plan(path))["rows"], 1)
            path.write_bytes(b" " * (module.MAX_BYTES + 1))
            with self.assertRaises(module.InvalidPlan):
                module.load_plan(path)
            path.write_text('{"value":1e999}')
            with self.assertRaises(module.InvalidPlan):
                module.load_plan(path)

    def test_dataset_separate_and_unresolved_hold(self):
        plan = fixture()
        item = plan["records"][0]
        item["recommendation"] = "REVIEW_DATASET_POINTER_SECOND"
        item["target"]["type"] = "dataset"
        self.assertEqual(module.validate(plan)["counts"], {"REVIEW_DATASET_POINTER_SECOND": 1})
        item["recommendation"] = "HOLD_UNRESOLVED_POINTER"
        item["target"] = None
        self.assertEqual(module.validate(plan)["counts"], {"HOLD_UNRESOLVED_POINTER": 1})


if __name__ == "__main__":
    unittest.main()
