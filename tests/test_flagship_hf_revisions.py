"""Flagship Hub revisions are recorded observations, never admission."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "data" / "flagship_hf_revisions_20261226.json"
EXPECTED = {
    "hf_model:SZLHOLDINGS/SZL-Khipu-1.5B-GGUF": "16d9e0653d8bc015969f3d14aea2c4807e4e57d3",
    "hf_model:SZLHOLDINGS/SZL-Khipu-1.5B-abstain": "4c2a9d841dcb98da9d951cb1885af850da1c5a64",
    "hf_model:SZLHOLDINGS/SZL-Forge-1.5B-ReceiptAgent": "ef4846e52ee8b9a9e4d2014a1339fb14781e54c8",
}


class FlagshipRevisionTests(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads(DOC.read_text(encoding="utf-8"))

    def test_exact_dec26_revisions_are_recorded(self):
        got = {m["asset_id"]: m["hub_revision"] for m in self.doc["models"]}
        self.assertEqual(got, EXPECTED)
        for revision in got.values():
            self.assertRegex(revision, r"^[0-9a-f]{40}$")
            self.assertNotIn(revision, {"0" * 40})

    def test_records_do_not_claim_qualification_or_admission(self):
        for m in self.doc["models"]:
            self.assertEqual(m["evidence_state"], "REVISION_OBSERVED")
            self.assertEqual(m["admission"], "HOLD")
            self.assertEqual(m["hub_visibility_observed"], "public")
            self.assertEqual(
                set(m["qualification"]),
                {"byte_verified", "rights_verified", "training_qualified", "eval_qualified", "serving_qualified"},
            )
            self.assertTrue(all(v == "UNKNOWN" for v in m["qualification"].values()))
            self.assertTrue(m["source_pin_state"].endswith("_deferred"))

    def test_flagships_remain_in_public_asset_map(self):
        am = json.loads((ROOT / "asset_map.json").read_text(encoding="utf-8"))
        ids = {a["id"] for a in am["assets"] if a["type"] == "models" and a["private"] is False}
        for asset_id in EXPECTED:
            self.assertIn(asset_id.split(":", 1)[1], ids)


if __name__ == "__main__":
    unittest.main()
