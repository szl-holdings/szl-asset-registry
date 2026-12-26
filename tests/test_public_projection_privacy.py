"""Public projection must not name HF assets that are private on the Dec 26 census.

The deny list stores only SHA-256 digests of fully private HF ids, so this
public test names no private asset. It scans every tracked text file for
``SZLHOLDINGS/<name>`` tokens and fails if any token digest is denied.
Git history before the redaction commit is not rewritten and is out of scope.
"""
import hashlib
import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DENY = ROOT / "data" / "public_projection_deny_hashes_20261226.json"
TOKEN = re.compile(r"SZLHOLDINGS/[A-Za-z0-9._-]+")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _denied():
    doc = json.loads(DENY.read_text(encoding="utf-8"))
    hashes = doc["denied_id_sha256"]
    assert doc["count"] == len(hashes) == len(set(hashes))
    assert all(HEX64.fullmatch(h) for h in hashes)
    return set(hashes)


def _tracked_files():
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.split("\n")
    return [p for p in out if p and "__pycache__" not in p]


def scan(paths_and_text, denied):
    hits = []
    for path, text in paths_and_text:
        for match in TOKEN.finditer(text):
            token = match.group(0).rstrip(".")
            if hashlib.sha256(token.encode("utf-8")).hexdigest() in denied:
                hits.append(path)
    return hits


class PublicProjectionPrivacyTests(unittest.TestCase):
    def test_no_tracked_file_names_a_fully_private_hf_asset(self):
        denied = _denied()
        files = []
        for rel in _tracked_files():
            try:
                files.append((rel, (ROOT / rel).read_text(encoding="utf-8")))
            except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
                continue
        self.assertGreater(len(files), 20)
        hits = scan(files, denied)
        # Report only file paths and counts, never the matched private id.
        self.assertEqual(hits, [], "private HF id present in: %s" % sorted(set(hits)))

    def test_scanner_detects_a_denied_digest(self):
        denied = _denied()
        sample = sorted(denied)[0]
        self.assertEqual(len(sample), 64)
        # Synthetic token whose digest is denied cannot be constructed without the
        # preimage; instead verify the digest comparison path with a crafted set.
        token = "SZLHOLDINGS/synthetic-private-fixture"
        crafted = {hashlib.sha256(token.encode()).hexdigest()}
        self.assertEqual(scan([("x.json", '{"id": "' + token + '"}')], crafted), ["x.json"])
        self.assertEqual(scan([("x.json", '{"id": "SZLHOLDINGS/public-fixture"}')], crafted), [])

    def test_asset_map_rows_are_not_labeled_public_when_unknown(self):
        am = json.loads((ROOT / "asset_map.json").read_text(encoding="utf-8"))
        self.assertTrue(all(isinstance(a["private"], bool) for a in am["assets"]))
        receipt = [a for a in am["assets"] if a["id"] == "SZLHOLDINGS/SZL-Forge-1.5B-ReceiptAgent"]
        self.assertEqual(len(receipt), 1)
        self.assertIs(receipt[0]["private"], False)


if __name__ == "__main__":
    unittest.main()
