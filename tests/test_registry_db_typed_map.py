"""The same Hub repository ID in different namespaces is not one asset."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from registry_db import loader
from registry_db.ingest.build_snapshot import typed_asset_map
from registry_db.ingest.gh_refs import scan
from registry_db_fixtures import write_raw
import ingest_snapshot_helper as helper


class TypedMapTests(unittest.TestCase):
    def test_inbound_refs_keep_the_hub_type_through_sqlite_ingest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            write_raw(str(raw))
            hid = "SZLHOLDINGS/shared"
            inventory = raw / "hf/hf_inventory.json"
            data = json.loads(inventory.read_text())
            for kind, count_field in (("model", "numModels"), ("dataset", "numDatasets"),
                                      ("space", "numSpaces"), ("kernel", "numKernels")):
                block = data["kinds"][kind]
                block["items"].append({"id": hid, "private": False, "sha": "f" * 40})
                block["count"] += 1
                block["unique"] += 1
                data["overview_counts"][count_field] += 1
            models = data["kinds"]["model"]
            for spelling in ("Twins", "twins"):
                models["items"].append({"id": f"SZLHOLDINGS/{spelling}", "private": False})
                models["count"] += 1
                models["unique"] += 1
                data["overview_counts"]["numModels"] += 1
            inventory.write_text(json.dumps(data))
            lines = [
                "https://huggingface.co/SZLHOLDINGS/shared",
                "https://huggingface.co/datasets/SZLHOLDINGS/SHARED",
                "https://huggingface.co/spaces/SZLHOLDINGS/shared",
                "https://huggingface.co/kernels/SZLHOLDINGS/shared",
                '"SZLHOLDINGS/shared"',
                "https://huggingface.co/spaces/SZLHOLDINGS/no-source",
                '"SZLHOLDINGS/no-source"',
                "https://huggingface.co/SZLHOLDINGS/TWINS",
                "https://huggingface.co/SZLHOLDINGS/Twins",
            ]
            refs = []
            scan("\n".join(lines), "README.md", "core", refs)
            refs.append(dict(refs[0], target_id="foreign/shared", evidence_path="core:README.md#L10"))
            (raw / "github/candidate_bindings.json").write_text(json.dumps({"refs": refs}))
            snapshot = helper.build(str(raw), str(root))
            db = root / "registry.db"
            self.assertEqual(loader.load(db, snapshot)["status"], "complete")
            with closing(sqlite3.connect(db)) as conn:
                bindings = conn.execute(
                    "SELECT asset_id, evidence_path, binding_grade FROM source_bindings "
                    "WHERE binding_kind='reference_only' AND asset_id GLOB 'hf_*' ORDER BY evidence_path"
                ).fetchall()
                candidates = conn.execute("SELECT COUNT(*) FROM candidate_refs WHERE kind='hf'").fetchone()[0]
            self.assertEqual(candidates, len(refs))
            expected = [
                (f"hf_{kind}:{hid}", f"core:README.md#L{line}", "referenced")
                for line, kind in enumerate(("model", "dataset", "space", "kernel"), start=1)
            ]
            expected.append(("hf_model:SZLHOLDINGS/Twins", "core:README.md#L9", "referenced"))
            self.assertEqual(bindings, expected)

    def test_cross_type_hints_keep_distinct_sources_and_methods(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            write_raw(str(raw))
            map_path = raw / "github/asset_map_szl-asset-registry.json"
            hid = "SZLHOLDINGS/declared-model"
            # Deliberately reverse source choices and mapping method.
            map_path.write_text(json.dumps({"assets": [
                {"id": hid, "type": "models", "source_repo": "core", "method": "card"},
                {"id": hid, "type": "spaces", "source_repo": "secret", "method": "override"},
            ]}))
            inventory = raw / "hf/hf_inventory.json"
            data = json.loads(inventory.read_text())
            data["kinds"]["space"]["items"].append({"id": hid, "private": True, "sha": "f"*40})
            data["kinds"]["space"]["count"] = 2
            data["kinds"]["space"]["unique"] = 2
            data["overview_counts"]["numSpaces"] = 2
            inventory.write_text(json.dumps(data))
            snap = helper.build(str(raw), str(root))
            rows = {b["asset_id"]: b for b in snap["bindings"]
                    if b["kind"] == "declared_map" and b["asset_id"].endswith(hid)}
            self.assertEqual(set(rows), {"hf_model:" + hid, "hf_space:" + hid})
            self.assertEqual(rows["hf_model:" + hid]["upstream_asset_id"], "github_repo:szl-holdings/core")
            self.assertEqual(rows["hf_space:" + hid]["upstream_asset_id"], "github_repo:szl-holdings/secret")
            self.assertIn("assets[models:" + hid + "](method=card)", rows["hf_model:" + hid]["evidence_path"])
            self.assertIn("assets[spaces:" + hid + "](method=override)", rows["hf_space:" + hid]["evidence_path"])
            self.assertTrue(all(b["grade"] == "declared" for b in rows.values()))

    def test_untyped_hint_cannot_be_guessed(self):
        with self.assertRaisesRegex(ValueError, "missing or unsupported type"):
            typed_asset_map([{"id": "SZLHOLDINGS/x", "source_repo": "core"}])

    def test_duplicate_typed_hint_fails_closed(self):
        row = {"id": "SZLHOLDINGS/x", "type": "models", "source_repo": "core"}
        with self.assertRaisesRegex(ValueError, "duplicate typed"):
            typed_asset_map([row, dict(row, source_repo="secret")])

    def test_only_matching_kind_receives_hint(self):
        row = {"id": "SZLHOLDINGS/x", "type": "datasets", "source_repo": "core"}
        index = typed_asset_map([row])
        self.assertEqual(index.get(("dataset", row["id"])), row)
        self.assertIsNone(index.get(("space", row["id"])))

    def test_foreign_namespace_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "invalid Hub identity"):
            typed_asset_map([{"type": "models", "id": "other/x"}])


if __name__ == "__main__":
    unittest.main()
