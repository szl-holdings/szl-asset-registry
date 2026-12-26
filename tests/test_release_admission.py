from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from registry_db import migrate, release, release_store
from tests import release_fixtures as fixtures


class ReleaseSchemaTests(unittest.TestCase):
    def test_canonical_bytes_and_release_identity_are_deterministic(self):
        first = release.prepare_manifest(fixtures.base_manifest())
        second = release.prepare_manifest(fixtures.base_manifest())
        self.assertEqual(release.canonical_bytes(first), release.canonical_bytes(second))
        self.assertEqual(first["release_id"], second["release_id"])
        self.assertNotIn(b" ", release.canonical_bytes(first))
        volatile = copy.deepcopy(first)
        volatile["issued_at"] = "2026-05-31T00:00:00Z"
        volatile["expires_at"] = "2028-01-01T00:00:00Z"
        self.assertEqual(release.release_id_for(first), release.release_id_for(volatile))
        stable = copy.deepcopy(first)
        stable["deployment"]["config_sha256"] = "0" * 64
        self.assertNotEqual(release.release_id_for(first), release.release_id_for(stable))
        stable["source"]["build_workflow_run_id"] = "99999999"
        self.assertNotEqual(release.release_id_for(first), release.release_id_for(stable))

    def test_release_identity_matches_forge_encoding(self):
        payload = {"schema": "example", "z": "é", "a": 1}
        identity_bytes = (json.dumps(
            payload, indent=2, sort_keys=True, ensure_ascii=False,
        ) + "\n").encode("utf-8")
        expected = hashlib.sha256(
            b"szl.release-identity/v1\0" + identity_bytes,
        ).hexdigest()
        self.assertEqual(release.release_identity_bytes(payload), identity_bytes)
        self.assertEqual(release.release_id_for(payload), expected)
        self.assertRegex(release.release_id_for(payload), r"^[0-9a-f]{64}$")

    def test_duplicate_json_and_sensitive_fields_are_rejected(self):
        with self.assertRaises(release.ReleaseError) as caught:
            release.load_json('{"schema":"x","schema":"y"}')
        self.assertEqual(caught.exception.code, "DUPLICATE_RECORD")
        manifest = fixtures.base_manifest()
        manifest["token"] = "not-a-real-token"
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "SENSITIVE_FIELD")

    def test_public_projection_drops_private_records_and_secrets(self):
        public = release.prepare_manifest(fixtures.base_manifest())
        envelope = {
            "public": public,
            "private_records": {"tenant_data": "private", "token": "private"},
        }
        projected = release.public_projection(envelope)
        self.assertEqual(projected, public)
        self.assertNotIn("private_records", projected)
        self.assertNotIn("tenant_data", json.dumps(projected))

    def test_schema_rejects_wrong_lineage_type_and_mutable_revision(self):
        manifest = fixtures.base_manifest()
        manifest["model_lineage"]["base"]["repo_type"] = "dataset"
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "WRONG_REPO_TYPE")
        manifest = fixtures.base_manifest()
        manifest["hf_repos"][0]["revision"] = "main"
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "INVALID_REVISION")

    def test_invalid_manifest_digest_has_typed_error(self):
        manifest = fixtures.base_manifest()
        manifest["source"]["artifact_sha256"] = "not-a-digest"
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "INVALID_DIGEST")

    def test_sensitive_projection_covers_secret_key_forms(self):
        envelope = {
            "public": {
                "schema": "example", "secret_key": "x", "db_password": "x",
                "secret.key": "x", "db password": "x", "tenantData": "x",
                "privateRecords": {"x": "y"}, "apiKeys": ["x"],
                "tokenValue": "x", "secretKeys": ["x"], "dbPasswords": ["x"],
                "tenantInfo": "x", "privateRecordList": ["x"],
                "apikeys": ["x"], "APIKeys": ["x"], "tokenvalue": "x",
                "DBPasswords": ["x"], "authorizationheader": "x",
                "AUTHORIZATIONHEADER": "x", "authorizationHeaders": "x",
            },
            "private records": {"token": "x"},
        }
        self.assertEqual(release.public_projection(envelope), {"schema": "example"})
        for raw in (
            '{"secret_key":"x"}', '{"secret.key":"x"}',
            '{"db password":"x"}', '{"private records":{}}',
            '{"apiKeys":["x"]}', '{"tokenValue":"x"}',
            '{"secretKeys":["x"]}', '{"dbPasswords":["x"]}',
            '{"tenantInfo":"x"}', '{"privateRecordList":["x"]}',
            '{"apikeys":["x"]}', '{"APIKeys":["x"]}',
            '{"tokenvalue":"x"}', '{"DBPasswords":["x"]}',
            '{"tökén":"x"}', '{"authorizationheader":"Bearer x"}',
            '{"AUTHORIZATIONHEADER":"Bearer x"}', '{"authorizationHeaders":"Bearer x"}',
        ):
            with self.assertRaises(release.ReleaseError) as caught:
                release.load_json(raw)
            self.assertEqual(caught.exception.code, "SENSITIVE_FIELD")
            parsed = release.load_json(raw, allow_sensitive=True)
            self.assertEqual(release.public_projection(parsed), {})
        parsed = release.load_json(
            '{"recordé":"private","signature":"sig"}', allow_sensitive=True,
        )
        self.assertEqual(release.public_projection(parsed), {"signature": "sig"})

    def test_duplicate_artifact_path_is_rejected_even_with_new_digest(self):
        manifest = fixtures.base_manifest()
        manifest["hf_repos"][0]["artifacts"].append({"path": "model.safetensors", "sha256": "d" * 64})
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "DUPLICATE_RECORD")

    def test_zero_artifact_digest_and_zero_revision_are_rejected(self):
        manifest = fixtures.base_manifest()
        manifest["hf_repos"][0]["artifacts"].append({"path": "placeholder.bin", "sha256": "0" * 64})
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "INVALID_DIGEST")
        manifest = fixtures.base_manifest()
        manifest["hf_repos"][0]["revision"] = "0" * 40
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "INVALID_REVISION")
        manifest = fixtures.base_manifest()
        manifest["source"]["source_commit"] = "0" * 40
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "INVALID_REVISION")

    def test_false_typed_slugs_are_rejected(self):
        for slug in ("SZLHOLDINGS/..", "SZLHOLDINGS/.", "SZLHOLDINGS/.hidden", "SZLHOLDINGS/a--b", "../demo"):
            manifest = fixtures.base_manifest()
            manifest["hf_repos"][0]["repo_id"] = slug
            with self.subTest(slug=slug), self.assertRaises(release.ReleaseError) as caught:
                release.prepare_manifest(manifest)
            self.assertEqual(caught.exception.code, "INVALID_STRING")
        manifest = fixtures.base_manifest()
        manifest["source"]["github_repo"] = "szl-holdings/.."
        with self.assertRaises(release.ReleaseError) as caught:
            release.prepare_manifest(manifest)
        self.assertEqual(caught.exception.code, "INVALID_STRING")

    def test_release_workflow_binds_and_replaces_signing_assets(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release-sign.yml").read_text()
        self.assertIn("Bind manifest to current tag", workflow)
        self.assertNotIn("SIGN_UPLOAD_MODE=append", workflow)
        self.assertNotIn("SIGN_UPLOAD_MODE=", workflow)
        self.assertIn("--clobber", workflow)
        self.assertIn("release-manifest.receipt.json", workflow)
        self.assertIn("release-manifest.signing-payload.json", workflow)
        self.assertIn("cosign sign-blob", workflow)
        upload = workflow.split("      - name: Upload signing assets", 1)[1]
        for asset in (
            "release-manifest.json", "release-manifest.json.sig",
            "release-manifest.json.crt", "release-manifest.receipt.json",
        ):
            self.assertIn(asset, upload)
        self.assertLess(
            workflow.index("Canonicalize new or reused manifest bytes"),
            workflow.index("Sign canonical record and receipt payload"),
        )
        self.assertLess(
            workflow.index("Sign canonical record and receipt payload"),
            workflow.index("Upload signing assets"),
        )


class ReleaseAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.pair = fixtures.make_pair()

    def test_happy_path_is_production_ready(self):
        decision = fixtures.verify(self.pair)
        self.assertTrue(decision["admit"])
        self.assertTrue(decision["qualified"])
        self.assertEqual(decision["status"], release.PRODUCTION_READY)
        self.assertTrue(all(value is True for value in decision["checks"].values()))
        self.assertTrue(decision["hf_readback"])
        self.assertTrue(decision["rollback_replay"])
        self.assertEqual(decision["differences"], [])

    def test_build_verified_and_deployed_verified_are_distinct(self):
        manifest = fixtures.base_manifest()
        manifest["deployment"] = None
        # Construct the build-only bundle from the complete fixture so all
        # remaining proofs are well-formed while deployment is unknown.
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = [check for check in fixtures.valid_checks(complete)
                  if check["name"] not in {"deployment_matches", "runtime_healthy"}]
        manifest["rollback_target"] = None
        pair = fixtures.make_pair(manifest, checks)
        decision = fixtures.verify(pair, approved_rollback_targets=set())
        self.assertEqual(decision["status"], release.BUILD_VERIFIED)
        self.assertFalse(decision["admit"])
        self.assertEqual(decision["checks"]["deployment_matches"], "UNKNOWN")

        deployed = fixtures.verify(self.pair, approved_rollback_targets=None)
        self.assertEqual(deployed["status"], release.DEPLOYED_VERIFIED)
        self.assertTrue(deployed["admit"])
        self.assertFalse(deployed["qualified"])
        self.assertEqual(deployed["rollback_replay"], "UNKNOWN")

    def test_missing_data_is_unknown_and_cannot_qualify(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = [check for check in fixtures.valid_checks(complete)
                  if check["name"] not in {"deployment_matches", "runtime_healthy"}]
        pair = fixtures.make_pair(complete, checks)
        decision = fixtures.verify(pair)
        self.assertEqual(decision["checks"]["deployment_matches"], "UNKNOWN")
        self.assertEqual(decision["checks"]["runtime_healthy"], "UNKNOWN")
        self.assertFalse(decision["admit"])
        self.assertFalse(decision["qualified"])

    def test_stale_manifest_fails_closed(self):
        decision = fixtures.verify(self.pair, now="2028-01-01T00:00:00Z")
        self.assertIn("STALE_MANIFEST", decision["reasons"])
        self.assertEqual(decision["checks"]["evidence_fresh"], False)
        self.assertFalse(decision["admit"])

    def test_mismatched_revision_has_exact_difference(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = fixtures.valid_checks(complete)
        checks[0]["proof"]["source_commit"] = "0" * 40
        checks[0]["proof_sha256"] = release.sha256_json(checks[0]["proof"])
        decision = fixtures.verify(fixtures.make_pair(complete, checks))
        self.assertEqual(decision["checks"]["source_verified"], False)
        self.assertIn("MISMATCHED_REVISION", decision["reasons"])
        self.assertIn("/source/source_commit", {item["path"] for item in decision["differences"]})

    def test_unprepared_manifest_cannot_skip_receipt_target_binding(self):
        raw = fixtures.base_manifest()
        signed_manifest = release.seal_record(
            raw, fixtures.signer, action="release.manifest.sign",
            target="0" * 64, at=raw["issued_at"],
        )
        prepared = release.prepare_manifest(raw)
        bundle = release.make_evidence_bundle(
            prepared, fixtures.valid_checks(prepared), fixtures.NOW,
        )
        signed_evidence = release.sign_evidence(bundle, fixtures.signer, at=fixtures.NOW)
        decision = fixtures.verify((signed_manifest, signed_evidence))
        self.assertIn("INVALID_RECEIPT", decision["reasons"])
        self.assertFalse(decision["admit"])
        self.assertFalse(decision["qualified"])

    def test_unsigned_evidence_cannot_qualify(self):
        signed_manifest, signed_evidence = self.pair
        del signed_evidence["signature"]
        decision = fixtures.verify((signed_manifest, signed_evidence))
        self.assertIn("UNSIGNED_EVIDENCE", decision["reasons"])
        self.assertFalse(decision["admit"])
        self.assertFalse(decision["qualified"])

    def test_wrong_hf_repo_type_has_exact_difference(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = fixtures.valid_checks(complete)
        checks[-1]["proof"]["repos"][0]["repo_type"] = "dataset"
        checks[-1]["proof_sha256"] = release.sha256_json(checks[-1]["proof"])
        decision = fixtures.verify(fixtures.make_pair(complete, checks))
        self.assertEqual(decision["hf_readback"], False)
        self.assertIn("HF_READBACK_MISMATCH", decision["reasons"])
        self.assertIn("STABLE_CONTENT_CONFLICT", decision["reasons"])
        self.assertIn("/hf_repos/0/repo_type", {item["path"] for item in decision["differences"]})

    def test_volatile_readback_difference_is_publication_lag(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = fixtures.valid_checks(complete)
        proof = checks[-1]["proof"]
        proof["observed_hub_revision_before_binding"] = "0" * 40
        proof["hub_files"] = [{"path": "publication.json", "sha256": "0" * 64}]
        proof["runtime"] = {
            "inference": {"latency_ms": 10, "p50_latency_ms": 12},
            "memory": {"value": 123}, "observed_at": fixtures.NOW,
        }
        checks[-1]["proof_sha256"] = release.sha256_json(proof)
        lag = fixtures.verify(fixtures.make_pair(complete, checks))
        self.assertEqual(lag["status"], release.HOLD)
        self.assertEqual(lag["publication_status"], "PUBLICATION_LAG")
        self.assertIn("PUBLICATION_LAG", lag["reasons"])
        self.assertFalse(lag["admit"])
        self.assertFalse(lag["qualified"])
        self.assertTrue(lag["release_identity_readback_verified"])
        self.assertFalse(lag["exact_byte_readback_verified"])
        differences = {item["field"]: item for item in lag["publication_differences"]}
        self.assertEqual(differences["observed_hub_revision_before_binding"]["existing"], "0" * 40)
        self.assertIsNone(differences["observed_hub_revision_before_binding"]["intended"])
        self.assertIn("runtime", differences)
        ready = fixtures.verify(self.pair)
        self.assertTrue(release.merge_decisions(lag, ready)["qualified"])

    def test_nonvolatile_readback_file_change_is_conflict(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = fixtures.valid_checks(complete)
        proof = checks[-1]["proof"]
        proof["hub_files"] = [{"path": "weights.bin", "sha256": "0" * 64}]
        checks[-1]["proof_sha256"] = release.sha256_json(proof)
        decision = fixtures.verify(fixtures.make_pair(complete, checks))
        self.assertEqual(decision["status"], release.DENIED)
        self.assertIn("STABLE_CONTENT_CONFLICT", decision["reasons"])
        self.assertFalse(decision["qualified"])

    def test_infinite_and_nan_ttl_cannot_bypass_freshness(self):
        for ttl in (float("inf"), float("nan")):
            decision = fixtures.verify(self.pair, now="2028-01-01T00:00:00Z", evidence_ttl_seconds=ttl)
            self.assertIn("INVALID_TTL", decision["reasons"])
            self.assertFalse(decision["qualified"])

    def test_incomplete_hf_inventory_and_lineage_cannot_pass(self):
        for mutate in (
            lambda manifest: manifest["hf_repos"][0].__setitem__("revision", None),
            lambda manifest: manifest.__setitem__("model_lineage", None),
        ):
            manifest = fixtures.base_manifest()
            mutate(manifest)
            pair = fixtures.make_pair(manifest)
            decision = fixtures.verify(pair)
            self.assertFalse(decision["qualified"])
            self.assertEqual(decision["checks"]["artifacts_match"], "UNKNOWN")
            self.assertEqual(decision["hf_readback"], "UNKNOWN")
            self.assertIn("INCOMPLETE_HF_INVENTORY", decision["reasons"])

    def test_null_test_digest_is_unknown(self):
        manifest = fixtures.base_manifest()
        manifest["evidence"]["tests"][0]["sha256"] = None
        decision = fixtures.verify(fixtures.make_pair(manifest))
        self.assertEqual(decision["checks"]["tests_passed"], "UNKNOWN")
        self.assertFalse(decision["qualified"])

    def test_receipt_resolution_is_required_and_verified(self):
        unknown = fixtures.verify(self.pair, receipt_verifier=None)
        self.assertIn("RECEIPT_RESOLUTION_UNKNOWN", unknown["reasons"])
        self.assertFalse(unknown["qualified"])
        invalid = fixtures.verify(self.pair, receipt_verifier=lambda *_args: False)
        self.assertIn("INVALID_RECEIPT_REFERENCE", invalid["reasons"])
        self.assertFalse(invalid["qualified"])

    def test_rollback_requires_full_deployment_binding(self):
        mismatch = fixtures.verify(self.pair, approved_rollback_targets={
            (fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA, fixtures.TARGET, "0" * 40),
        })
        self.assertIn("ROLLBACK_TARGET_MISMATCH", mismatch["reasons"])
        self.assertFalse(mismatch["qualified"])
        pair_only = fixtures.verify(self.pair, approved_rollback_targets={
            (fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA),
        })
        self.assertEqual(pair_only["rollback_replay"], "UNKNOWN")
        self.assertFalse(pair_only["qualified"])

    def test_admit_is_exactly_the_eight_conjunct_formula(self):
        decision = fixtures.verify(self.pair, approved_rollback_targets={
            (fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA, fixtures.TARGET, "0" * 40),
        })
        self.assertTrue(all(decision["checks"][name] is True for name in release.ADMISSION_CHECKS))
        self.assertTrue(decision["admit"])
        self.assertFalse(decision["qualified"])
        self.assertEqual(decision["status"], release.DENIED)

    def test_merged_rollback_failure_preserves_admit_formula(self):
        denied = fixtures.verify(self.pair, approved_rollback_targets={
            (fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA, fixtures.TARGET, "0" * 40),
        })
        ready = fixtures.verify(self.pair)
        volatile = release.prepare_manifest(fixtures.base_manifest())
        volatile["expires_at"] = "2027-02-01T00:00:00Z"
        later_volatile = fixtures.verify(fixtures.make_pair(volatile))
        for later in (ready, later_volatile):
            merged = release.merge_decisions(denied, later)
            self.assertEqual(merged["status"], release.DENIED)
            self.assertFalse(merged["qualified"])
            self.assertEqual(merged["admit"], release.admission_formula(merged["checks"]))
            self.assertTrue(merged["admit"])
            self.assertIn("LATER_SUCCESS_SUPPRESSED", merged["reasons"])

    def test_rollback_validator_cannot_bypass_allowlist_binding(self):
        decision = fixtures.verify(
            self.pair, approved_rollback_targets=None,
            rollback_validator=lambda _target: True,
        )
        self.assertEqual(decision["rollback_replay"], "UNKNOWN")
        self.assertNotEqual(decision["status"], release.PRODUCTION_READY)
        self.assertFalse(decision["qualified"])
        self.assertIn("ROLLBACK_APPROVAL_UNKNOWN", decision["reasons"])

        mismatched = {(fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA, fixtures.TARGET, "0" * 40)}
        decision = fixtures.verify(
            self.pair, approved_rollback_targets=mismatched,
            rollback_validator=lambda _target: True,
        )
        self.assertEqual(decision["rollback_replay"], False)
        self.assertIn("ROLLBACK_TARGET_MISMATCH", decision["reasons"])
        self.assertFalse(decision["qualified"])

        pair_only = {(fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA)}
        decision = fixtures.verify(
            self.pair, approved_rollback_targets=pair_only,
            rollback_validator=lambda _target: True,
        )
        self.assertEqual(decision["rollback_replay"], "UNKNOWN")
        self.assertFalse(decision["qualified"])

        full = {(fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA, fixtures.TARGET, fixtures.DEPLOY_REVISION)}
        decision = fixtures.verify(
            self.pair, approved_rollback_targets=full,
            rollback_validator=lambda _target: False,
        )
        self.assertEqual(decision["rollback_replay"], False)
        self.assertFalse(decision["qualified"])

    def test_indexed_proof_receipts_are_self_targeted_and_action_bound(self):
        record = {"schema": "example.proof", "observed_at": fixtures.NOW}
        digest = release.sha256_bytes(release.canonical_bytes(record))
        signed = release.seal_record(
            record, fixtures.signer, action="release.evidence.sign",
            target=digest, at=fixtures.NOW,
        )
        self.assertTrue(release.open_indexed_receipt(signed, fixtures.verifier, digest))

        def resign(envelope):
            receipt = envelope["receipt"]
            entry = {field: receipt[field] for field in (
                "seq", "receipt_id", "prev_hash", "actor", "actor_kind", "action",
                "target", "reason", "payload", "at",
            )}
            receipt["entry_hash"] = release.receipts.entry_hash(entry)
            envelope["signature"] = fixtures.signer(release.signing_payload_bytes(envelope))
            return envelope

        bad_action = copy.deepcopy(signed)
        bad_action["receipt"]["action"] = "release.other"
        # Re-sign after changing the action so the test reaches action validation.
        bad_action = resign(bad_action)
        with self.assertRaises(release.ReleaseError) as caught:
            release.open_indexed_receipt(bad_action, fixtures.verifier, digest)
        self.assertEqual(caught.exception.code, "INVALID_RECEIPT")

        bad_id = copy.deepcopy(signed)
        bad_id["receipt"]["receipt_id"] = "rcpt-wrong"
        bad_id = resign(bad_id)
        with self.assertRaises(release.ReleaseError) as caught:
            release.open_indexed_receipt(bad_id, fixtures.verifier, digest)
        self.assertEqual(caught.exception.code, "INVALID_RECEIPT")

        raw = fixtures.base_manifest()
        raw_digest = release.sha256_bytes(release.canonical_bytes(raw))
        raw_signed = release.seal_record(
            raw, fixtures.signer, action="release.manifest.sign",
            target=raw_digest, at=raw["issued_at"],
        )
        with self.assertRaises(release.ReleaseError) as caught:
            release.open_indexed_receipt(raw_signed, fixtures.verifier, raw_digest)
        self.assertEqual(caught.exception.code, "INVALID_RECEIPT")
        with self.assertRaises(release.ReleaseError) as caught:
            release.open_signed_record(
                raw_signed, fixtures.verifier, release.MANIFEST_SCHEMA,
                expected_target=raw_digest,
            )
        self.assertEqual(caught.exception.code, "INVALID_RECEIPT")
        for bad_kind in ("bogus", "evidence"):
            with self.assertRaises(release.ReleaseError):
                release.open_signed_record(
                    raw_signed, fixtures.verifier, release.MANIFEST_SCHEMA, kind=bad_kind,
                )

        manifest = release.prepare_manifest(fixtures.base_manifest())
        signed_manifest = release.sign_manifest(manifest, fixtures.signer, at=manifest["issued_at"])
        with self.assertRaises(release.ReleaseError) as caught:
            release.open_indexed_receipt(
                signed_manifest, fixtures.verifier, signed_manifest["record_sha256"],
            )
        self.assertEqual(caught.exception.code, "INVALID_RECEIPT")

    def test_rehashed_receipt_target_tampering_is_rejected(self):
        signed_manifest, signed_evidence = copy.deepcopy(self.pair)
        receipt = signed_manifest["receipt"]
        receipt["target"] = "0" * 64
        entry = {field: receipt[field] for field in (
            "seq", "receipt_id", "prev_hash", "actor", "actor_kind", "action",
            "target", "reason", "payload", "at",
        )}
        receipt["entry_hash"] = release.receipts.entry_hash(entry)
        decision = fixtures.verify((signed_manifest, signed_evidence))
        self.assertIn("INVALID_RECEIPT", decision["reasons"])
        self.assertFalse(decision["qualified"])

    def test_rehashed_receipt_actor_tampering_invalidates_pair_signature(self):
        signed_manifest, signed_evidence = copy.deepcopy(self.pair)
        receipt = signed_manifest["receipt"]
        receipt["actor"] = "unauthorized-actor"
        entry = {field: receipt[field] for field in (
            "seq", "receipt_id", "prev_hash", "actor", "actor_kind", "action",
            "target", "reason", "payload", "at",
        )}
        receipt["entry_hash"] = release.receipts.entry_hash(entry)
        decision = fixtures.verify((signed_manifest, signed_evidence))
        self.assertIn("INVALID_SIGNATURE", decision["reasons"])
        self.assertFalse(decision["qualified"])

    def test_unauthorized_publisher_fails(self):
        decision = fixtures.verify(self.pair, authorized_publishers={"some-other-publisher"})
        self.assertEqual(decision["checks"]["policy_authorized"], False)
        self.assertIn("UNAUTHORIZED_PUBLISHER", decision["reasons"])
        self.assertFalse(decision["admit"])

    def test_invalid_digest_fails_closed(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        signed_manifest = release.sign_manifest(complete, fixtures.signer, at=complete["issued_at"])
        checks = fixtures.valid_checks(complete)
        checks[4]["proof"]["artifact_sha256"] = "invalid"
        checks[4]["proof_sha256"] = release.sha256_json(checks[4]["proof"])
        bundle = release.make_evidence_bundle(complete, checks, fixtures.NOW)
        decision = fixtures.verify((signed_manifest, fixtures.seal_unchecked(bundle)))
        self.assertIn("INVALID_DIGEST", decision["reasons"])
        self.assertFalse(decision["admit"])

    def test_duplicate_record_fails_closed(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        signed_manifest = release.sign_manifest(complete, fixtures.signer, at=complete["issued_at"])
        checks = fixtures.valid_checks(complete)
        checks.append(copy.deepcopy(checks[0]))
        bundle = release.make_evidence_bundle(complete, checks, fixtures.NOW)
        decision = fixtures.verify((signed_manifest, fixtures.seal_unchecked(bundle)))
        self.assertIn("DUPLICATE_RECORD", decision["reasons"])
        self.assertFalse(decision["admit"])

    def test_expired_authorization_fails(self):
        manifest = fixtures.base_manifest()
        manifest["expires_at"] = "2028-01-01T00:00:00Z"
        observed = "2027-01-01T00:00:00Z"
        pair = fixtures.make_pair(manifest, observed_at=observed)
        decision = fixtures.verify(pair, now=observed)
        self.assertIn("EXPIRED_AUTHORIZATION", decision["reasons"])
        self.assertEqual(decision["checks"]["policy_authorized"], False)

    def test_unavailable_runtime_fails(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = fixtures.valid_checks(complete)
        checks[6]["proof"]["healthy"] = False
        checks[6]["proof_sha256"] = release.sha256_json(checks[6]["proof"])
        decision = fixtures.verify(fixtures.make_pair(complete, checks))
        self.assertEqual(decision["checks"]["runtime_healthy"], False)
        self.assertIn("RUNTIME_UNAVAILABLE", decision["reasons"])

    def test_hf_readback_is_required_for_artifact_match(self):
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = [check for check in fixtures.valid_checks(complete) if check["name"] != "hf_readback"]
        decision = fixtures.verify(fixtures.make_pair(complete, checks))
        self.assertEqual(decision["hf_readback"], "UNKNOWN")
        self.assertEqual(decision["checks"]["artifacts_match"], "UNKNOWN")
        self.assertFalse(decision["admit"])
        self.assertFalse(decision["qualified"])

    def test_lineage_only_hf_readback_cannot_be_skipped(self):
        manifest = fixtures.base_manifest()
        manifest["hf_repos"] = []
        complete = release.prepare_manifest(manifest)
        for mode in ("missing", "unknown"):
            checks = fixtures.valid_checks(complete)
            if mode == "missing":
                checks = [check for check in checks if check["name"] != "hf_readback"]
            else:
                next(check for check in checks if check["name"] == "hf_readback")["status"] = "UNKNOWN"
            decision = fixtures.verify(fixtures.make_pair(complete, checks))
            self.assertEqual(decision["hf_readback"], "UNKNOWN")
            self.assertEqual(decision["checks"]["artifacts_match"], "UNKNOWN")
            self.assertFalse(decision["admit"])
            self.assertFalse(decision["qualified"])

    def test_later_success_does_not_overwrite_earlier_failure(self):
        denied = fixtures.verify(self.pair, authorized_publishers={"other"})
        ready = fixtures.verify(self.pair)
        merged = release.merge_decisions(denied, ready)
        self.assertEqual(merged["status"], release.DENIED)
        self.assertFalse(merged["admit"])
        self.assertFalse(merged["qualified"])
        self.assertEqual(merged["suppressed_later_status"], release.PRODUCTION_READY)
        self.assertIn("LATER_SUCCESS_SUPPRESSED", merged["reasons"])

    def test_later_incomplete_evidence_does_not_hide_approval(self):
        ready = fixtures.verify(self.pair)
        complete = release.prepare_manifest(fixtures.base_manifest())
        checks = [check for check in fixtures.valid_checks(complete) if check["name"] != "hf_readback"]
        incomplete = fixtures.verify(fixtures.make_pair(complete, checks))
        merged = release.merge_decisions(ready, incomplete)
        self.assertFalse(merged["qualified"])
        self.assertEqual(merged["hf_readback"], "UNKNOWN")

    def test_repeated_failure_is_idempotent(self):
        first = fixtures.verify(self.pair, authorized_publishers={"other"})
        second = fixtures.verify(self.pair, authorized_publishers={"other"})
        self.assertEqual(first, second)
        self.assertEqual(release.merge_decisions(first, second), first)

    def test_idempotent_retry_has_same_identity_and_decision(self):
        first = fixtures.make_pair()
        second = fixtures.make_pair()
        self.assertEqual(first[0], second[0])
        self.assertEqual(fixtures.verify(first), fixtures.verify(second))


class ReleaseStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="szl-release-store-test-")
        self.db = os.path.join(self.directory, "registry.db")
        release_store.initialize(self.db)
        self.conn = release_store.connect(self.db)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.directory, ignore_errors=True)

    def _record_pair(self, manifest, approved):
        pair = fixtures.make_pair(manifest)
        full_approval = set()
        deployment = manifest.get("deployment")
        for entry in approved:
            if len(entry) == 2 and deployment is not None:
                full_approval.add((entry[0], entry[1], deployment["target"], deployment["deployed_revision"]))
            else:
                full_approval.add(entry)
        result = release_store.record_release(
            self.conn, pair[0], pair[1], signature_verifier=fixtures.verifier,
            evidence_signature_verifier=fixtures.verifier,
            receipt_verifier=fixtures.receipt_verifier,
            authorized_publishers={fixtures.PUBLISHER}, now=fixtures.NOW,
            approved_rollback_targets=full_approval,
        )
        return pair, result

    def _make_approved_pair(self):
        # The first record uses an explicitly supplied test-only approval set;
        # the second record points to the actual first record for rollback.
        prior = fixtures.base_manifest()
        prior["source"]["source_commit"] = "9" * 40
        prior["source"]["build_workflow"] = fixtures.WORKFLOW.replace(fixtures.COMMIT, "9" * 40)
        prior_pair, prior_result = self._record_pair(prior, {(fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA)})
        self.assertEqual(prior_result["status"], "recorded")
        prior_id = prior_result["release_id"]
        prior_digest = prior_result["manifest_sha256"]
        current = fixtures.base_manifest()
        current["rollback_target"] = {
            "release_id": prior_id, "manifest_sha256": prior_digest,
            "deployment_target": fixtures.TARGET,
            "deployed_revision": fixtures.DEPLOY_REVISION,
        }
        current_pair, current_result = self._record_pair(current, {(prior_id, prior_digest)})
        self.assertEqual(current_result["status"], "recorded")
        return prior_pair, current_pair, prior_id, current_result["release_id"]

    def _record_current(self, pair, manifest):
        target = manifest["rollback_target"]
        return release_store.record_release(
            self.conn, pair[0], pair[1], signature_verifier=fixtures.verifier,
            evidence_signature_verifier=fixtures.verifier,
            receipt_verifier=fixtures.receipt_verifier,
            authorized_publishers={fixtures.PUBLISHER}, now=fixtures.NOW,
            approved_rollback_targets={(target["release_id"], target["manifest_sha256"],
                                        target["deployment_target"], target["deployed_revision"])},
        )

    def test_unprepared_record_public_projection_uses_prepared_identity(self):
        raw = fixtures.base_manifest()
        prepared = release.prepare_manifest(raw)
        signed_manifest = release.seal_record(
            raw, fixtures.signer, action="release.manifest.sign",
            target=prepared["release_id"], at=raw["issued_at"],
        )
        bundle = release.make_evidence_bundle(
            prepared, fixtures.valid_checks(prepared), fixtures.NOW,
        )
        signed_evidence = release.sign_evidence(bundle, fixtures.signer, at=fixtures.NOW)
        result = release_store.record_release(
            self.conn, signed_manifest, signed_evidence,
            signature_verifier=fixtures.verifier,
            evidence_signature_verifier=fixtures.verifier,
            receipt_verifier=fixtures.receipt_verifier,
            authorized_publishers={fixtures.PUBLISHER}, now=fixtures.NOW,
            approved_rollback_targets={(
                fixtures.PRIOR_RELEASE, fixtures.PRIOR_SHA,
                fixtures.TARGET, fixtures.DEPLOY_REVISION,
            )},
        )
        self.assertEqual(result["status"], "recorded")
        public = release_store.public_release(self.conn, prepared["release_id"], fixtures.verifier)
        self.assertTrue(public["verified"])
        self.assertEqual(public["release"], release.public_projection(prepared))
        self.assertEqual(public["release"]["release_id"], prepared["release_id"])
        self.assertEqual(public["decision"]["manifest_sha256"], release.manifest_digest(prepared))

    def test_exact_retry_and_volatile_lag_are_no_overwrite(self):
        _prior, current, _prior_id, current_id = self._make_approved_pair()
        current_manifest = release.prepare_manifest(current[0]["record"])
        retry = self._record_current(current, current_manifest)
        self.assertEqual(retry["status"], "already_recorded")

        volatile = copy.deepcopy(current_manifest)
        volatile["expires_at"] = "2027-02-01T00:00:00Z"
        volatile_pair = fixtures.make_pair(volatile)
        lag = self._record_current(volatile_pair, volatile)
        self.assertEqual(lag["status"], "PUBLICATION_LAG")
        self.assertFalse(lag["publication_complete"])
        self.assertEqual(lag["release_id"], current_id)
        self.assertFalse(lag["decision"]["qualified"])
        self.assertFalse(lag["decision"]["admit"])
        self.assertEqual(lag["decision"]["checks"]["artifacts_match"], "UNKNOWN")
        difference = next(item for item in lag["publication_differences"]
                          if item["field"] == "expires_at")
        self.assertEqual(difference["existing"], current_manifest["expires_at"])
        self.assertEqual(difference["intended"], volatile["expires_at"])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM release_decisions WHERE release_id=?", (current_id,),
        ).fetchone()[0], 1)
        self.assertEqual(self.conn.execute(
            "SELECT manifest_sha256 FROM release_manifests WHERE release_id=?", (current_id,),
        ).fetchone()[0], release.manifest_digest(current_manifest))

    def test_stable_change_gets_new_identity_and_tamper_fails_closed(self):
        _prior, current, _prior_id, current_id = self._make_approved_pair()
        current_manifest = release.prepare_manifest(current[0]["record"])
        changed = copy.deepcopy(current_manifest)
        changed["deployment"]["config_sha256"] = "0" * 64
        changed.pop("release_id", None)  # derive the new stable-content identity
        changed_pair = fixtures.make_pair(changed)
        result = self._record_current(changed_pair, changed)
        self.assertEqual(result["status"], "recorded")
        self.assertNotEqual(result["release_id"], current_id)
        self.assertEqual(self.conn.execute(
            "SELECT manifest_sha256 FROM release_manifests WHERE release_id=?", (current_id,),
        ).fetchone()[0], release.manifest_digest(current_manifest))

        # Simulate a tampered existing row with the same ID but different stable
        # bytes.  Drop the guard only in this synthetic tamper fixture; the
        # original signed retry must not overwrite or hide the altered row.
        self.conn.execute("DROP TRIGGER release_manifests_no_update")
        tampered = copy.deepcopy(current_manifest)
        tampered["deployment"]["config_sha256"] = "1" * 64
        self.conn.execute(
            "UPDATE release_manifests SET manifest_json=?, manifest_sha256=? WHERE release_id=?",
            (release.canonical_json(tampered),
             release.sha256_bytes(release.canonical_bytes(tampered)), current_id),
        )
        with self.assertRaises(release.ReleaseError) as caught:
            self._record_current(current, current_manifest)
        self.assertEqual(caught.exception.code, "STABLE_CONTENT_CONFLICT")

    def test_same_digest_different_bytes_fails_closed(self):
        _prior, current, _prior_id, current_id = self._make_approved_pair()
        current_manifest = release.prepare_manifest(current[0]["record"])
        self.conn.execute("DROP TRIGGER release_manifests_no_update")
        self.conn.execute(
            "UPDATE release_manifests SET manifest_json=manifest_json || ' ' WHERE release_id=?",
            (current_id,),
        )
        with self.assertRaises(release.ReleaseError) as caught:
            self._record_current(current, current_manifest)
        self.assertEqual(caught.exception.code, "EXACT_BYTE_CONFLICT")

    def test_database_row_and_signature_tampering_are_detected(self):
        _prior, _current, _prior_id, current_id = self._make_approved_pair()
        self.conn.execute("DROP TRIGGER release_decisions_no_update")
        self.conn.execute("UPDATE release_decisions SET qualified=0 WHERE release_id=?", (current_id,))
        with self.assertRaises(release.ReleaseError) as caught:
            release_store.verify_database(self.conn, fixtures.verifier, require_authentication=True)
        self.assertEqual(caught.exception.code, "INVALID_DECISION")

        # Restore the row in this synthetic fixture, then alter signed bytes
        # without re-signing them.  Authentication must reject the record.
        self.conn.execute("UPDATE release_decisions SET qualified=1 WHERE release_id=?", (current_id,))
        row = self.conn.execute(
            "SELECT signed_record_json FROM release_manifests WHERE release_id=?", (current_id,),
        ).fetchone()
        signed = json.loads(row[0])
        signed["record"]["source"]["source_commit"] = "0" * 40
        self.conn.execute("DROP TRIGGER release_manifests_no_update")
        self.conn.execute(
            "UPDATE release_manifests SET signed_record_json=? WHERE release_id=?",
            (release.canonical_json(signed), current_id),
        )
        with self.assertRaises(release.ReleaseError):
            release_store.verify_database(self.conn, fixtures.verifier, require_authentication=True)

    def test_database_decision_must_reference_manifest_bytes(self):
        _prior, _current, _prior_id, current_id = self._make_approved_pair()
        row = self.conn.execute(
            "SELECT * FROM release_decisions WHERE release_id=?", (current_id,),
        ).fetchone()
        decision = json.loads(row["decision_json"])
        decision["manifest_sha256"] = "0" * 64
        decision["decision_sha256"] = release.sha256_json({
            key: value for key, value in decision.items() if key != "decision_sha256"
        })
        # Rehash the complete row/JSON pair so this test reaches the
        # decision-to-manifest cross-binding check, not an earlier hash check.
        self.conn.execute("DROP TRIGGER release_decisions_no_update")
        self.conn.execute(
            "UPDATE release_decisions SET decision_json=?, decision_sha256=? WHERE release_id=?",
            (release.canonical_json(decision), decision["decision_sha256"], current_id),
        )
        with self.assertRaises(release.ReleaseError) as caught:
            release_store.verify_database(self.conn, fixtures.verifier, require_authentication=True)
        self.assertEqual(caught.exception.code, "DECISION_BINDING_MISMATCH")
        with self.assertRaises(release.ReleaseError) as caught:
            release_store.public_release(self.conn, current_id, fixtures.verifier)
        self.assertEqual(caught.exception.code, "DECISION_BINDING_MISMATCH")

    def test_database_rejects_orphan_decision_with_null_manifest_digest(self):
        db_path = os.path.join(self.directory, "orphan.db")
        release_store.initialize(db_path)
        conn = release_store.connect(db_path)
        try:
            conn.execute("PRAGMA foreign_keys=OFF")
            release_id = "0" * 64
            decision = {
                "release_id": release_id, "manifest_sha256": None,
                "status": "HOLD", "admit": False, "qualified": False,
            }
            decision["decision_sha256"] = release.sha256_json(decision)
            conn.execute(
                "INSERT INTO release_decisions (decision_sha256,release_id,previous_decision_sha256,decision_json,status,admitted,qualified,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (decision["decision_sha256"], release_id, None,
                 release.canonical_json(decision), "HOLD", 0, 0, fixtures.NOW),
            )
            with self.assertRaises(release.ReleaseError) as caught:
                release_store.verify_database(conn, fixtures.verifier, require_authentication=True)
            self.assertEqual(caught.exception.code, "DECISION_BINDING_MISMATCH")
        finally:
            conn.close()

    def test_database_row_key_must_match_signed_release_identity(self):
        db_path = os.path.join(self.directory, "cloned-row.db")
        release_store.initialize(db_path)
        conn = release_store.connect(db_path)
        try:
            prepared_b = release.prepare_manifest(fixtures.base_manifest())
            signed_b = release.sign_manifest(prepared_b, fixtures.signer, at=prepared_b["issued_at"])
            digest_b = release.manifest_digest(prepared_b)
            row_a = "0" * 64
            self.assertNotEqual(row_a, prepared_b["release_id"])
            conn.execute(
                "INSERT INTO release_manifests (release_id,manifest_sha256,signed_record_json,manifest_json,created_at) "
                "VALUES (?,?,?,?,?)",
                (row_a, digest_b, release.canonical_json(signed_b),
                 release.canonical_json(prepared_b), fixtures.NOW),
            )
            # Start with a semantically valid approval so the test isolates
            # the row-key/signed-identity binding rather than decision flags.
            decision = fixtures.verify(fixtures.make_pair())
            decision["release_id"] = row_a
            decision["manifest_sha256"] = digest_b
            decision["decision_sha256"] = release.sha256_json({
                key: value for key, value in decision.items() if key != "decision_sha256"
            })
            conn.execute(
                "INSERT INTO release_decisions (decision_sha256,release_id,previous_decision_sha256,decision_json,status,admitted,qualified,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (decision["decision_sha256"], row_a, None, release.canonical_json(decision),
                 release.PRODUCTION_READY, 1, 1, fixtures.NOW),
            )
            operations = (
                lambda: release_store.verify_database(conn),
                lambda: release_store.verify_database(conn, fixtures.verifier, require_authentication=True),
                lambda: release_store.public_release(conn, row_a, fixtures.verifier),
                lambda: release_store.get_approved_manifest(conn, row_a, fixtures.verifier),
            )
            for operation in operations:
                with self.assertRaises(release.ReleaseError) as caught:
                    operation()
                self.assertEqual(caught.exception.code, "RELEASE_ID_MISMATCH")
        finally:
            conn.close()

    def test_database_rejects_semantically_forged_approval(self):
        _prior, _current, _prior_id, current_id = self._make_approved_pair()
        row = self.conn.execute(
            "SELECT * FROM release_decisions WHERE release_id=?", (current_id,),
        ).fetchone()
        decision = json.loads(row["decision_json"])
        decision["checks"] = {name: False for name in release.ADMISSION_CHECKS}
        decision["admit"] = False
        decision["qualified"] = True
        decision["status"] = release.DENIED
        decision["failure_latched"] = True
        decision["hf_readback"] = False
        decision["rollback_replay"] = False
        decision["publication_status"] = "UNKNOWN"
        decision["release_identity_readback_verified"] = False
        decision["exact_byte_readback_verified"] = False
        decision["decision_sha256"] = release.sha256_json({
            key: value for key, value in decision.items() if key != "decision_sha256"
        })
        self.conn.execute("DROP TRIGGER release_decisions_no_update")
        self.conn.execute(
            "UPDATE release_decisions SET decision_json=?, decision_sha256=?, status=?, admitted=?, qualified=? WHERE release_id=?",
            (release.canonical_json(decision), decision["decision_sha256"], release.DENIED,
             0, 1, current_id),
        )
        operations = (
            lambda: release_store.verify_database(self.conn, fixtures.verifier, require_authentication=True),
            lambda: release_store.get_approved_manifest(self.conn, current_id, fixtures.verifier),
            lambda: release_store._approved_targets(self.conn, fixtures.verifier),
        )
        for operation in operations:
            with self.assertRaises(release.ReleaseError) as caught:
                operation()
            self.assertEqual(caught.exception.code, "INVALID_DECISION")

    def test_replay_does_not_commit_caller_transaction(self):
        _prior, _current, _prior_id, current_id = self._make_approved_pair()
        self.conn.execute("BEGIN")
        with self.assertRaises(sqlite3.OperationalError):
            release_store.replay_rollback(
                self.conn, current_id, signature_verifier=fixtures.verifier,
                receipt_verifier=fixtures.receipt_verifier,
            )
        self.assertTrue(self.conn.in_transaction)
        self.conn.execute("ROLLBACK")

    def test_rollback_replay_checks_database_compatibility(self):
        _prior, _current, _prior_id, current_id = self._make_approved_pair()
        replay = release_store.replay_rollback(
            self.conn, current_id, signature_verifier=fixtures.verifier,
            receipt_verifier=fixtures.receipt_verifier,
        )
        self.assertTrue(replay["database_compatible"])
        self.assertEqual(replay["replay"]["replay_status"], "VERIFIED_APPROVED_RECORD")
        again = release_store.replay_rollback(
            self.conn, current_id, signature_verifier=fixtures.verifier,
            receipt_verifier=fixtures.receipt_verifier,
        )
        self.assertEqual(replay["rollback_id"], again["rollback_id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM release_rollbacks").fetchone()[0], 1)
        self.assertTrue(release_store.verify_database(self.conn))

    def test_existing_database_gains_only_additive_migration(self):
        old_dir = os.path.join(self.directory, "old-migrations")
        os.mkdir(old_dir)
        files = migrate.load_files()[:4]
        for item in files:
            shutil.copyfile(
                os.path.join(migrate.MIG_DIR, item["name"]),
                os.path.join(old_dir, item["name"]),
            )
        manifest = "".join("%s  %s\n" % (item["sha256"], item["name"]) for item in files)
        Path(old_dir, "MANIFEST.sha256").write_bytes(manifest.encode("ascii"))
        old_db = os.path.join(self.directory, "old.db")
        migrate.apply(old_db, mig_dir=old_dir)
        release_store.initialize(old_db)
        conn = release_store.connect(old_db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM registry_migrations").fetchone()[0], 5)
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='release_manifests'"
            ).fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='assets'"
            ).fetchone())
            self.assertTrue(release_store.verify_database(conn))
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
