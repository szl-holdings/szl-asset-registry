"""Deterministic synthetic fixtures for release-admission unit tests.

No fixture is evidence about a real SZL asset.  Signatures are test-only
hash-based callbacks and all URLs use the reserved .invalid domain.
"""
from __future__ import annotations

import copy
import hashlib

from registry_db import release

NOW = "2026-06-01T00:00:00Z"
COMMIT = "a" * 40
HF_REVISION = "b" * 40
ADAPTER_REVISION = "4" * 40
DEPLOY_REVISION = "5" * 40
BUILD_SHA = "c" * 64
WHEEL_SHA = "d" * 64
HF_SHA = "e" * 64
CONFIG_SHA = "f" * 64
TEST_SHA = "6" * 64
RECEIPT_SHA = "7" * 64
PRIOR_SHA = "8" * 64
PRIOR_RELEASE = "9" * 64
PUBLISHER = "szl-holdings"
TARGET = "cloudflare:worker:demo"
WORKFLOW = "szl-holdings/szl-asset-registry/.github/workflows/release-sign.yml@" + COMMIT


def signer(canonical):
    return "test-signature-" + hashlib.sha256(canonical).hexdigest()


def verifier(canonical, signature):
    return signature == signer(canonical)


def receipt_verifier(digest, _name, _proof):
    return digest == RECEIPT_SHA


def base_manifest():
    return {
        "schema": release.MANIFEST_SCHEMA,
        "source": {
            "github_repo": "szl-holdings/szl-asset-registry",
            "source_commit": COMMIT,
            "build_workflow": WORKFLOW,
            "build_workflow_run_id": "123456789",
            "artifact_sha256": BUILD_SHA,
        },
        "pypi": {
            "project": "szl-asset-registry",
            "version": "0.1.0",
            "wheel_filename": "szl_asset_registry-0.1.0-py3-none-any.whl",
            "wheel_sha256": WHEEL_SHA,
        },
        "hf_repos": [{
            "repo_type": "model",
            "repo_id": "SZLHOLDINGS/demo",
            "revision": HF_REVISION,
            "artifacts": [{"path": "model.safetensors", "sha256": HF_SHA}],
        }],
        "model_lineage": {
            "base": {
                "repo_type": "model", "repo_id": "SZLHOLDINGS/base",
                "revision": HF_REVISION,
            },
            "adapters": [{
                "repo_type": "model", "repo_id": "SZLHOLDINGS/adapter",
                "revision": ADAPTER_REVISION,
                "artifacts": [{"path": "adapter.safetensors", "sha256": HF_SHA}],
            }],
        },
        "deployment": {
            "target": TARGET,
            "deployed_revision": DEPLOY_REVISION,
            "environment": "production",
            "config_sha256": CONFIG_SHA,
        },
        "evidence": {
            "tests": [{
                "id": "unit", "sha256": TEST_SHA,
                "provenance": "https://example.invalid/tests/unit.json",
            }],
            "provenance": "https://example.invalid/provenance.json",
            "license": "Apache-2.0",
            "authorization": {
                "publisher": PUBLISHER,
                "reference": "https://example.invalid/authorization",
                "expires_at": "2027-01-01T00:00:00Z",
            },
        },
        "issued_at": NOW,
        "expires_at": "2027-01-01T00:00:00Z",
        "verifier_version": release.VERIFIER_VERSION,
        "rollback_target": {
            "release_id": PRIOR_RELEASE,
            "manifest_sha256": PRIOR_SHA,
            "deployment_target": TARGET,
            "deployed_revision": DEPLOY_REVISION,
        },
    }


def valid_checks(manifest, observed_at=NOW):
    source = manifest["source"]
    deployment = manifest["deployment"]
    authorization = manifest["evidence"]["authorization"]
    return [
        release.evidence_check("source_verified", "PASS", {
            "github_repo": source["github_repo"], "source_commit": source["source_commit"],
            "receipt_sha256": RECEIPT_SHA,
        }),
        release.evidence_check("build_attested", "PASS", {
            "github_repo": source["github_repo"], "source_commit": source["source_commit"],
            "build_workflow": source["build_workflow"],
            "build_workflow_run_id": source["build_workflow_run_id"],
            "artifact_sha256": source["artifact_sha256"], "receipt_sha256": RECEIPT_SHA,
        }),
        release.evidence_check("tests_passed", "PASS", {
            "tests": [{"id": "unit", "sha256": TEST_SHA, "passed": True}],
            "receipt_sha256": RECEIPT_SHA,
        }),
        release.evidence_check("policy_authorized", "PASS", {
            "publisher": authorization["publisher"], "reference": authorization["reference"],
            "expires_at": authorization["expires_at"], "license": manifest["evidence"]["license"],
            "provenance": manifest["evidence"]["provenance"], "receipt_sha256": RECEIPT_SHA,
        }),
        release.evidence_check("artifacts_match", "PASS", {
            "artifact_sha256": source["artifact_sha256"],
            "inventory_sha256": release.sha256_json(release.artifact_inventory(manifest)),
            "receipt_sha256": RECEIPT_SHA,
        }),
        release.evidence_check("deployment_matches", "PASS", {
            "target": deployment["target"], "deployed_revision": deployment["deployed_revision"],
            "environment": deployment["environment"], "config_sha256": deployment["config_sha256"],
            "receipt_sha256": RECEIPT_SHA,
        }),
        release.evidence_check("runtime_healthy", "PASS", {
            "target": deployment["target"], "healthy": True, "observed_at": observed_at,
            "receipt_sha256": RECEIPT_SHA,
        }),
        release.evidence_check("evidence_fresh", "PASS", {
            "observed_at": observed_at, "receipt_sha256": RECEIPT_SHA,
        }),
        release.evidence_check("hf_readback", "PASS", {
            "repos": release.hf_inventory(manifest),
            "inventory_sha256": release.hf_inventory_digest(manifest),
            "receipt_sha256": RECEIPT_SHA,
        }),
    ]


def make_pair(manifest=None, checks=None, observed_at=NOW, evidence_signer=signer):
    manifest = release.prepare_manifest(copy.deepcopy(manifest or base_manifest()))
    signed_manifest = release.sign_manifest(manifest, signer, at=manifest["issued_at"])
    if checks is None:
        checks = valid_checks(manifest, observed_at)
    bundle = release.make_evidence_bundle(manifest, checks, observed_at)
    signed_evidence = release.sign_evidence(bundle, evidence_signer, at=observed_at or NOW)
    return signed_manifest, signed_evidence


def verify(pair, **overrides):
    signed_manifest, signed_evidence = pair
    options = {
        "signature_verifier": verifier,
        "evidence_signature_verifier": verifier,
        "receipt_verifier": receipt_verifier,
        "authorized_publishers": {PUBLISHER},
        "now": NOW,
        "approved_rollback_targets": {(PRIOR_RELEASE, PRIOR_SHA, TARGET, DEPLOY_REVISION)},
    }
    options.update(overrides)
    return release.verify_admission(signed_manifest, signed_evidence, **options)


def seal_unchecked(bundle, action="release.evidence.sign"):
    """Seal a deliberately invalid fixture without running bundle validation."""
    return release.seal_record(bundle, signer, action=action, target=bundle.get("manifest_sha256"), at=NOW)
