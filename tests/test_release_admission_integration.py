"""Opt-in integration checks for an authorized release environment.

These tests are staged only.  They are skipped unless SZL_RELEASE_INTEGRATION=1
and require operator-supplied signed artifacts and expected output.  They do not
create tokens, deploy, merge, migrate a remote database, or run laptop workloads.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from registry_db import release, release_store
from tools.verify_release import CosignVerifier

ENABLED = os.environ.get("SZL_RELEASE_INTEGRATION") == "1"


def _approved_targets(value):
    result = set()
    for item in value.split(";"):
        if not item:
            continue
        identity, *binding = item.split(",")
        release_id, digest = identity.split("=", 1)
        if len(binding) != 2:
            raise ValueError("approved rollback requires release=digest,target,revision")
        result.add((release_id, digest, binding[0], binding[1]))
    return result or None


def _receipt_index_verifier(path, signature_verifier):
    index = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}

    def verify(digest, _name, proof):
        if proof.get("receipt_target") != digest:
            return False
        signed = index.get(digest)
        if signed is None:
            return False
        try:
            release.open_indexed_receipt(signed, signature_verifier, digest)
            return True
        except (KeyError, TypeError, ValueError, release.ReleaseError):
            return False

    return verify


@unittest.skipUnless(ENABLED, "integration tests require explicit SZL_RELEASE_INTEGRATION=1")
class ReleaseAdmissionIntegrationTests(unittest.TestCase):
    def test_signed_github_hf_evidence_matches_operator_expectation(self):
        """Verify supplied GitHub/HF evidence without contacting either service."""
        manifest_path = os.environ["SZL_RELEASE_MANIFEST"]
        evidence_path = os.environ["SZL_RELEASE_EVIDENCE"]
        expected_path = os.environ["SZL_RELEASE_EXPECTED_DECISION"]
        certificate = os.environ["SZL_RELEASE_COSIGN_CERTIFICATE"]
        identity = os.environ["SZL_RELEASE_COSIGN_IDENTITY"]
        verifier = CosignVerifier(certificate, identity)
        decision = release.verify_admission(
            release.load_json(Path(manifest_path).read_bytes()),
            release.load_json(Path(evidence_path).read_bytes()),
            signature_verifier=verifier,
            receipt_verifier=_receipt_index_verifier(
                os.environ.get("SZL_RELEASE_RECEIPT_INDEX"), verifier,
            ),
            authorized_publishers=set(os.environ.get("SZL_RELEASE_PUBLISHERS", "").split(",")) - {""},
            now=os.environ.get("SZL_RELEASE_NOW"),
            approved_rollback_targets=_approved_targets(
                os.environ.get("SZL_RELEASE_APPROVED_ROLLBACKS", ""),
            ),
        )
        expected = json.loads(Path(expected_path).read_text(encoding="utf-8"))
        self.assertEqual(decision, expected)
        if decision.get("qualified"):
            self.assertTrue(decision["hf_readback"])

    def test_d1_export_compatibility_is_checked_locally_only(self):
        """Replay an operator-supplied D1 export into a new local SQLite file."""
        export_path = os.environ["SZL_RELEASE_D1_EXPORT"]
        with tempfile.TemporaryDirectory(prefix="szl-d1-export-") as temporary:
            db_path = Path(temporary) / "registry.db"
            conn = None
            try:
                conn = sqlite3.connect(db_path)
                conn.executescript(Path(export_path).read_text(encoding="utf-8"))
                conn.close()
                conn = None
                release_store.initialize(str(db_path))
                conn = release_store.connect(str(db_path))
                self.assertTrue(release_store.verify_database(conn))
            finally:
                if conn is not None:
                    conn.close()


if __name__ == "__main__":
    unittest.main()
