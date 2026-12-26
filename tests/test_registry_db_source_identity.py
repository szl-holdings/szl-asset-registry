"""Source pins must identify the actual inventory row and upstream owner."""
import json
import tempfile
import unittest
from pathlib import Path

import ingest_snapshot_helper as helper
from registry_db_fixtures import write_raw


class SourceIdentityTests(unittest.TestCase):
    def bindings(self, key, owner="szl-holdings", target="SZLHOLDINGS/no-source", kind="model",
                 alternate=False, unknown=False):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw"
            write_raw(str(raw))
            path = raw / "hf/hf_source_bindings.json"
            record = json.loads(path.read_text())["items"]["space:SZLHOLDINGS/core-space"]
            record.pop("evidence_path")
            doc = record["doc"]
            doc["source"]["repository"] = f"{owner}/core"
            doc["target"] = {"repo_id": target, "repo_type": kind}
            if alternate:
                doc["schema"] = "szl.github-to-huggingface-source/v1"
                del doc["target"]
                doc["destination"] = {"repoId": target, "repoType": kind}
            if unknown:
                doc["schema"] = "unknown"
            path.write_text(json.dumps({"items": {key: record}}))
            snapshot = helper.build(str(raw), tmp)
            return [(item["asset_id"], item["grade"]) for item in snapshot["bindings"]
                    if item["kind"] == "source_binding_json"]

    def test_only_typed_inventory_identity_can_receive_source_pin(self):
        key = "model:SZLHOLDINGS/no-source"
        self.assertEqual(self.bindings(key), [("hf_model:SZLHOLDINGS/no-source", "verified_pin")])
        for invalid in ("unknown:SZLHOLDINGS/no-source", "SZLHOLDINGS/no-source",
                        "model:foreign/no-source", "model:no-source"):
            with self.subTest(key=invalid):
                self.assertEqual(self.bindings(invalid), [])

    def test_contradictory_document_cannot_receive_source_pin(self):
        for changes in ({"owner": "foreign"}, {"target": "SZLHOLDINGS/different"},
                        {"kind": "dataset"}):
            with self.subTest(changes=changes):
                self.assertEqual(self.bindings("model:SZLHOLDINGS/no-source", **changes), [])

    def test_alternate_schema_and_unrecognized_schema(self):
        key = "model:SZLHOLDINGS/no-source"
        self.assertEqual(self.bindings(key, alternate=True),
                         [("hf_model:SZLHOLDINGS/no-source", "verified_pin")])
        self.assertEqual(self.bindings(key, alternate=True, kind="space"), [])
        self.assertEqual(self.bindings(key, alternate=True, target="foreign/no-source"), [])
        self.assertEqual(self.bindings(key, unknown=True), [])
