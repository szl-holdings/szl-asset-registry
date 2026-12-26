#!/usr/bin/env python3
"""Offline release-admission verifier for signed manifest/evidence envelopes.

Without a cosign certificate this command intentionally reports unsigned /
unverifiable evidence and cannot qualify a release.  Real cosign verification
is opt-in and requires both a certificate and an identity; it never disables
transparency-log or certificate checks.  No network adapter is started by the
source-only test suite.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from registry_db import release  # noqa: E402


class CosignVerifier:
    """Verify one detached cosign signature over exact canonical bytes."""

    def __init__(self, certificate, identity):
        self.certificate = str(Path(certificate).resolve())
        self.identity = identity

    def __call__(self, canonical, signature):
        with tempfile.TemporaryDirectory(prefix="szl-cosign-verify-") as directory:
            payload = Path(directory) / "payload.json"
            sig = Path(directory) / "payload.sig"
            payload.write_bytes(canonical)
            sig.write_text(signature, encoding="ascii")
            command = [
                "cosign", "verify-blob", "--signature", str(sig),
                "--certificate", self.certificate,
                "--certificate-identity", self.identity, str(payload),
            ]
            try:
                completed = subprocess.run(
                    command, capture_output=True, text=True, timeout=30,
                )
            except (OSError, subprocess.TimeoutExpired):
                return False
            return completed.returncode == 0


class ReceiptIndexVerifier:
    """Resolve proof receipt digests to cosign-verified signed envelopes."""

    def __init__(self, path, signature_verifier):
        self.index = json.loads(Path(path).read_text(encoding="utf-8"))
        self.signature_verifier = signature_verifier

    def __call__(self, digest, _name, proof):
        if not callable(self.signature_verifier):
            return None
        if proof.get("receipt_target") != digest:
            return False
        signed = self.index.get(digest)
        if signed is None:
            return None
        try:
            release.open_indexed_receipt(signed, self.signature_verifier, digest)
            return True
        except (KeyError, TypeError, ValueError, release.ReleaseError):
            return False


def _rollback_targets(values):
    if not values:
        return None
    result = set()
    for value in values:
        for item in value.split(";"):
            if not item:
                continue
            identity, *binding = item.split(",")
            if "=" not in identity or len(binding) != 2:
                raise ValueError("approved rollback must be RELEASE_ID=SHA256,TARGET,REVISION")
            release_id, digest = identity.split("=", 1)
            if not release_id or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("approved rollback must be RELEASE_ID=SHA256,TARGET,REVISION")
            result.add((release_id, digest, binding[0], binding[1]))
    return result or None


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("manifest", help="signed manifest JSON envelope")
    result.add_argument("evidence", help="signed evidence-bundle JSON envelope")
    result.add_argument("--now", help="UTC evaluation time (for deterministic replay)")
    result.add_argument("--ttl-seconds", type=float, default=300)
    result.add_argument("--authorized-publisher", action="append", default=[],
                        help="allowed publisher; repeat for multiple publishers")
    result.add_argument("--approved-rollback", action="append", default=[],
                        help="approved RELEASE_ID=SHA256,TARGET,REVISION; repeat as needed")
    result.add_argument("--receipt-index",
                        help="JSON map of proof receipt SHA256 to signed receipt envelopes")
    result.add_argument("--cosign-certificate",
                        help="PEM certificate for detached cosign verification (integration use)")
    result.add_argument("--cosign-identity",
                        help="expected cosign certificate identity (integration use)")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    if bool(args.cosign_certificate) != bool(args.cosign_identity):
        sys.stderr.write("ERROR USAGE cosign certificate and identity must be supplied together\n")
        return 2
    try:
        signed_manifest = release.load_json(Path(args.manifest).read_bytes())
        signed_evidence = release.load_json(Path(args.evidence).read_bytes())
        verifier = None
        if args.cosign_certificate:
            verifier = CosignVerifier(args.cosign_certificate, args.cosign_identity)
        receipt_verifier = (
            ReceiptIndexVerifier(args.receipt_index, verifier) if args.receipt_index else None
        )
        decision = release.verify_admission(
            signed_manifest, signed_evidence,
            signature_verifier=verifier,
            receipt_verifier=receipt_verifier,
            authorized_publishers=set(args.authorized_publisher) if args.authorized_publisher else None,
            now=args.now,
            evidence_ttl_seconds=args.ttl_seconds,
            approved_rollback_targets=_rollback_targets(args.approved_rollback),
        )
    except (OSError, ValueError, release.ReleaseError) as exc:
        code = exc.code if isinstance(exc, release.ReleaseError) else "INPUT_ERROR"
        sys.stderr.write("ERROR %s %s\n" % (code, exc))
        return 2
    sys.stdout.write(json.dumps(decision, sort_keys=True, separators=(",", ":")) + "\n")
    return 0 if decision.get("qualified") is True else 1


if __name__ == "__main__":
    sys.exit(main())
