#!/usr/bin/env python3
"""Contract tests for fail-closed, read-only HF model hygiene census."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

# The existing protected CI targets this module by filename. Re-export the
# additive source-provenance tests without modifying workflow permissions.
PROVENANCE_SPEC = importlib.util.spec_from_file_location(
    "producer_provenance_tests", Path(__file__).with_name("test_producer_provenance.py")
)
_provenance_tests = importlib.util.module_from_spec(PROVENANCE_SPEC)
PROVENANCE_SPEC.loader.exec_module(_provenance_tests)
ProducerEvidenceTest = _provenance_tests.EvidenceTest

SPEC = importlib.util.spec_from_file_location(
    "audit_model_hygiene",
    Path(__file__).resolve().parents[1] / "tools" / "audit_model_hygiene.py",
)
hygiene = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hygiene)


def model(name, files, tags=None, task=None):
    return {
        "id": "SZLHOLDINGS/" + name,
        "sha": "abc",
        "siblings": [{"rfilename": f} for f in files],
        "tags": tags or [],
        "pipeline_tag": task,
    }


class HygieneTest(unittest.TestCase):
    def report(self, *objects):
        return hygiene.audit(list(objects), observed_at="2026-11-19T14:30:00Z")

    def test_software_model_is_not_a_trained_checkpoint(self):
        result = self.report(model("szl-kernels", ["README.md", "kernel.py"], ["software"]))
        self.assertEqual(result["counts"]["no_recognized_tensor_weight_file"], 1)
        self.assertEqual(result["counts"]["explicit_software_or_fixture"], 1)
        self.assertFalse(result["models"][0]["training_verified"])

    def test_adapter_variant_is_not_production_approved(self):
        result = self.report(model("willay-laptop-lora", ["adapter_model.safetensors", "README.md"]))
        self.assertEqual(result["counts"]["laptop_lora_variants"], 1)
        self.assertEqual(result["models"][0]["weight_file_count"], 1)
        self.assertFalse(result["models"][0]["promotion_authorized"])

    def test_empty_candidate_is_not_counted_as_trained(self):
        result = self.report(model("khipu-abstain-r3-candidate", ["README.md"], task="text-generation"))
        self.assertEqual(result["counts"]["candidate_or_research_only"], 1)
        self.assertEqual(result["counts"]["text_generation_label_without_recognized_tensor_weights"], 1)

    def test_receipt_filename_does_not_certify_training(self):
        result = self.report(model("receiptagent-v2-trained", [
            "README.md", "adapter_model.safetensors", "receipts/eval_battery.json"
        ]))
        row = result["models"][0]
        self.assertEqual(len(row["receipt_or_eval_json_names"]), 1)
        self.assertFalse(row["training_verified"])
        self.assertFalse(row["quality_verified"])

    def test_nontensor_model_does_not_get_spam_verdict(self):
        row = self.report(model("yachay-nano", ["model/weights.json", "README.md"]))["models"][0]
        self.assertIn("NO_RECOGNIZED_TENSOR_WEIGHT_FILE", row["flags"])
        self.assertNotIn("EXPLICIT_SOFTWARE_OR_FIXTURE_IN_MODEL_NAMESPACE", row["flags"])

    def test_card_and_license_observation_is_not_release_qualification(self):
        observed = self.report(model("public", [
            "README.md", "model.safetensors", "receipts/eval.json",
        ], ["license:apache-2.0", "text-generation"], task="text-generation"))
        row = observed["models"][0]
        self.assertTrue(row["model_card_readme_present"])
        self.assertTrue(row["license_metadata_present_not_rights_verified"])
        self.assertEqual(observed["counts"]["model_card_readme_missing"], 0)
        self.assertEqual(observed["counts"]["license_metadata_not_observed"], 0)
        self.assertFalse(row["training_verified"])
        self.assertFalse(row["quality_verified"])
        self.assertFalse(row["promotion_authorized"])

    def test_missing_readme_and_license_are_distinct_fail_closed_metadata(self):
        observed = self.report(model("missing", [
            "README.txt", "adapter_model.safetensors",
        ], ["license:unknown"], task="text-generation"))
        row = observed["models"][0]
        self.assertIn("MODEL_CARD_README_MISSING", row["flags"])
        self.assertIn("LICENSE_METADATA_NOT_OBSERVED", row["flags"])
        self.assertFalse(row["model_card_readme_present"])
        self.assertFalse(row["license_metadata_present_not_rights_verified"])
        self.assertEqual(observed["counts"]["model_card_readme_missing"], 1)
        self.assertEqual(observed["counts"]["license_metadata_not_observed"], 1)

    def test_license_other_is_observed_but_never_certified(self):
        row = self.report(model("custom-licensed", [
            "README.md", "weights.gguf",
        ], ["license:other"]))["models"][0]
        self.assertTrue(row["license_metadata_present_not_rights_verified"])
        self.assertFalse(row["promotion_authorized"])


    def test_duplicate_and_wrong_org_rejected(self):
        item = model("x", ["README.md"])
        with self.assertRaises(ValueError):
            self.report(item, item)
        with self.assertRaises(ValueError):
            self.report({"id": "Other/x", "siblings": []})

    def test_missing_or_duplicate_inventory_rejected(self):
        with self.assertRaises(ValueError):
            self.report({"id": "SZLHOLDINGS/x"})
        with self.assertRaises(ValueError):
            self.report(model("x", ["README.md", "README.md"]))

    def test_boundary_prevents_claiming_complete_at_cap(self):
        items = [model("repo-" + str(n), []) for n in range(hygiene.MAX_MODELS)]
        with self.assertRaises(ValueError):
            self.report(*items)

    def test_public_scope_preserves_existing_contract(self):
        report = self.report(model("public", ["README.md", "weights.gguf"]))
        self.assertEqual(report["scope"], "PUBLIC_API_ONLY")
        self.assertEqual(report["coverage"]["status"], "COMPLETE_FOR_RETURNED_PUBLIC_LIST_BELOW_API_CAP")

    def test_supplied_snapshot_private_rows_are_never_labeled_public(self):
        private_row = model("private-fixture", ["adapter_model.safetensors"])
        private_row["private"] = True
        public_row = model("public-fixture", ["README.md"])
        public_row["private"] = False
        report = hygiene.audit([private_row, public_row], observed_at="2026-12-01T00:00:00Z",
                               input_kind="provided_snapshot")
        self.assertEqual(report["scope"], "SUPPLIED_SNAPSHOT_ORIGIN_UNVERIFIED")
        self.assertEqual(report["source"], "CALLER_SUPPLIED_OFFLINE_SNAPSHOT")
        self.assertEqual(report["coverage"]["status"], "COMPLETE_FOR_RETURNED_INPUT_BELOW_API_CAP")
        self.assertEqual(report["counts"]["declared_private_model_rows"], 1)
        self.assertEqual(report["counts"]["declared_public_model_rows"], 1)
        self.assertEqual(report["counts"]["visibility_unspecified_rows"], 0)
        self.assertFalse(report["mutation_performed"])
        self.assertTrue(all(not row["training_verified"] for row in report["models"]))

    def test_public_api_private_row_conflict_fail_closed(self):
        private_row = model("private-fixture", [])
        private_row["private"] = True
        report = self.report(private_row)
        self.assertEqual(report["scope"], "PUBLIC_API_PRIVATE_ROW_CONFLICT")
        self.assertEqual(report["coverage"]["status"], "PROVENANCE_CONFLICT")

    def test_invalid_inventory_provenance_rejected(self):
        with self.assertRaises(ValueError):
            hygiene.audit([], observed_at="2026-12-01T00:00:00Z", input_kind="guess")

    def test_cli_supplied_snapshot_scope_round_trip(self):
        fixture = model("private-fixture", ["README.md", "model.safetensors"])
        fixture["private"] = True
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "snapshot.json"
            output = Path(tmp) / "audit.json"
            source.write_text(json.dumps([fixture]), encoding="utf-8")
            self.assertEqual(hygiene.main(["--snapshot", str(source), "--output", str(output)]), 0)
            report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["scope"], "SUPPLIED_SNAPSHOT_ORIGIN_UNVERIFIED")
        self.assertEqual(report["counts"]["declared_private_model_rows"], 1)
        self.assertFalse(report["models"][0]["training_verified"])

    def test_file_families_do_not_rewrite_provider_tag_or_infer_training(self):
        item = model("fixture", ["README.md", "weights.NPZ", "array.npy", "src/ref.py",
                                  "model.safetensors", "receipt.json"], ["szl-kind:card-only"])
        item["sha"] = "a" * 40
        item["siblings"][1].update({"blobId": "b" * 40, "lfs": {"sha256": "c" * 64}, "size": 123})
        row = self.report(item)["models"][0]
        self.assertEqual((row["kind"], row["repo"], row["sha"]),
                         ("model", "SZLHOLDINGS/fixture", "a" * 40))
        self.assertEqual(row["provider_classification_tags"], ["szl-kind:card-only"])
        self.assertEqual(row["weight_file_count"], 1)
        obs = row["file_observation"]
        self.assertEqual(obs["revision_state"], "REPORTED_COMMIT_SHA")
        self.assertEqual(obs["families"], {
            "documentation_like": ["README.md"], "source_like": ["src/ref.py"],
            "array_container_like": ["array.npy", "weights.NPZ"],
            "tensor_like": ["model.safetensors"], "other": ["receipt.json"],
        })
        array = next(f for f in obs["files"] if f["path"] == "weights.NPZ")
        self.assertEqual(array["reported_git_blob_id"], "b" * 40)
        self.assertEqual(array["reported_lfs_sha256"], "c" * 64)
        self.assertEqual(array["reported_size"], 123)
        self.assertFalse(obs["documentation_like_only_in_returned_list"])
        self.assertFalse(obs["bytes_verified"])
        self.assertFalse(obs["loader_verified"])
        self.assertFalse(obs["role_verified"])
        self.assertFalse(row["training_verified"])
        self.assertFalse(row["quality_verified"])
        self.assertFalse(row["promotion_authorized"])

    def test_array_only_fixture_remains_non_tensor_and_not_docs(self):
        # Synthetic fixture names inspired by two public card-reported roles:
        # MiniEmbed-Nano (deterministic table) and ReceiptAgent-Nano (synthetic
        # advisory policy head); neither role nor loader is verified by this audit.
        report = self.report(
            model("table-fixture", ["README.md", "table.npz"], ["szl-kind:card-only"]),
            model("head-fixture", ["README.md", "head.npz"], ["szl-kind:card-only"]),
            model("source-fixture", ["source.py"], ["szl-kind:card-only"]),
            model("docs-fixture", ["README.md", "LICENSE"]),
            model("empty-fixture", []),
        )
        self.assertEqual(report["counts"]["model_rows_with_array_container_like_files"], 2)
        self.assertEqual(report["counts"]["model_rows_with_source_like_files"], 1)
        self.assertEqual(report["counts"]["model_rows_with_documentation_like_only_list"], 1)
        for row in report["models"]:
            self.assertEqual(row["weight_file_count"], 0)
            self.assertFalse(row["training_verified"])
            obs = row["file_observation"]
            self.assertEqual(obs["revision_state"], "UNPINNED")
            if row["repo"].endswith("/empty-fixture"):
                self.assertEqual(obs["listing_state"], "EMPTY_RETURNED_LIST_NOT_PROOF")
                self.assertFalse(obs["documentation_like_only_in_returned_list"])

    def test_invalid_file_metadata_does_not_become_digest_or_size(self):
        item = model("invalid-meta", ["README.md"])
        item["siblings"][0].update({"blobId": "not-sha", "lfs": {"sha256": "bad"}, "size": True})
        obs = self.report(item)["models"][0]["file_observation"]["files"][0]
        self.assertIsNone(obs["reported_git_blob_id"])
        self.assertIsNone(obs["reported_lfs_sha256"])
        self.assertIsNone(obs["reported_size"])
        with self.assertRaises(ValueError):
            self.report(model("invalid-file", [""]))
        with self.assertRaises(ValueError):
            self.report({"id": "SZLHOLDINGS/unavailable", "siblings": None})

    def test_order_deterministic(self):
        names = [row["repo"] for row in self.report(model("z", []), model("a", []))["models"]]
        self.assertEqual(names, ["SZLHOLDINGS/a", "SZLHOLDINGS/z"])


if __name__ == "__main__":
    unittest.main()