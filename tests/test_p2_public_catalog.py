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


class P2PublicCatalogTests(unittest.TestCase):
    def test_public_projection_has_766_public_rows_and_no_denied_hf_ids(self):
        denied = set(json.loads(DENY.read_text(encoding="utf-8"))["denied_id_sha256"])
        rows = []
        for line in (P2 / "catalog.public.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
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


if __name__ == "__main__":
    unittest.main()
