"""Public P2 catalog projection stays public and schema-shaped."""
import hashlib
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P2 = ROOT / "registry" / "p2"
DENY = ROOT / "data" / "public_projection_deny_hashes_20261226.json"
TOKEN = re.compile(r"SZLHOLDINGS/[A-Za-z0-9._-]+")


def _rows():
    rows = []
    for line in (P2 / "catalog.public.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


class P2PublicCatalogTests(unittest.TestCase):
    def test_public_projection_has_766_public_rows_and_no_denied_hf_ids(self):
        denied = set(json.loads(DENY.read_text(encoding="utf-8"))["denied_id_sha256"])
        rows = _rows()
        self.assertEqual(len(rows), 766)
        self.assertEqual(len({r["asset_id"] for r in rows}), 766)
        self.assertTrue(all(r["visibility"] == "public" for r in rows))
        hits = []
        for path in sorted(P2.iterdir()):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            for match in TOKEN.finditer(text):
                token = match.group(0).rstrip(".")
                if hashlib.sha256(token.encode("utf-8")).hexdigest() in denied:
                    hits.append(path.name)
        self.assertEqual(hits, [], "private HF id present in: %s" % sorted(set(hits)))

    def test_required_p2_files_are_present(self):
        for name in (
            "README.md",
            "catalog.public.jsonl",
            "schema.json",
            "build_catalog.py",
            "summary.json",
            "P2_AUDIT_REPORT.md",
            "SHA256SUMS",
        ):
            self.assertTrue((P2 / name).is_file(), name)

    def test_v2_rows_match_schema_and_keep_review_metadata_non_mutating(self):
        schema = json.loads((P2 / "schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["$id"], "szl.p2-estate-catalog-row/v2")
        rows = _rows()
        try:
            import jsonschema
        except ImportError:  # pragma: no cover
            jsonschema = None
        for r in rows:
            self.assertEqual(r["catalog_version"], "p2-v2")
            self.assertIs(r["consolidation_review"]["mutation_allowed"], False)
            self.assertIsNone(r["retirement_dependency_map"]["proven_replacement"])
            self.assertIs(r["retirement_dependency_map"]["preserve_published_id"], True)
            for phase in ("P0", "P1", "P3", "P4", "P5", "P6"):
                self.assertEqual(r["evidence_factory_vnext"][phase]["status"], "UNKNOWN")
            if r["asset_kind"].startswith("hf_"):
                self.assertEqual(r["source_owner"]["producing_source"], "UNKNOWN")
            if jsonschema is not None:
                jsonschema.Draft202012Validator(schema).validate(r)
        self.assertFalse(any(r["license_evidence"]["status"] == "FILE_PRESENT_ID_UNKNOWN" for r in rows))


if __name__ == "__main__":
    unittest.main()
