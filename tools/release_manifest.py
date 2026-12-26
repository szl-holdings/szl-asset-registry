#!/usr/bin/env python3
"""Canonical release-manifest helpers (offline, stdlib only).

Examples:
  python tools/release_manifest.py canonicalize manifest.json manifest.canonical.json
  python tools/release_manifest.py signing-payload manifest.canonical.json signing.json
  python tools/release_manifest.py seal manifest.canonical.json manifest.sig signed.json
  python tools/release_manifest.py public signed.json public.json

The signature supplied to ``seal`` must be a cosign signature over the exact
bytes written by ``signing-payload`` (the canonical record+receipt pair), using
the same actor/timestamp/sequence options.  The existing release-sign workflow
uses cosign for that operation; this tool does not implement or bypass signature
verification.
"""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from registry_db import release  # noqa: E402

LEGACY_MANIFEST_SCHEMA = "szl.release-manifest/v1"


def _read(path):
    return release.load_json(Path(path).read_bytes())


def _write(path, value, canonical=False):
    data = release.canonical_bytes(value) if canonical else (release.canonical_json(value) + "\n").encode("ascii")
    Path(path).write_bytes(data)


def _manifest(value):
    if not isinstance(value, dict):
        raise release.ReleaseError("INVALID_SCHEMA", "manifest must be an object")
    if value.get("schema") == release.MANIFEST_SCHEMA:
        return release.prepare_manifest(value)
    if value.get("schema") == LEGACY_MANIFEST_SCHEMA:
        # Legacy release-sign artifacts remain signable, but cannot be admitted
        # by the v2 verifier.  Canonicalization does not promote their trust.
        release.canonical_bytes(value)
        return copy.deepcopy(value)
    raise release.ReleaseError("SCHEMA_MISMATCH", "unsupported manifest schema", "/schema")


def canonicalize(args):
    value = _manifest(_read(args.input))
    _write(args.output, value, canonical=True)
    return 0


def signing_payload(args):
    value = _manifest(_read(args.input))
    # The placeholder is never emitted or trusted.  With the receipt-entry
    # scheme it lets us reuse the exact same entry construction as seal_record.
    probe = release.seal_record(
        value, lambda _canonical: "placeholder", actor=args.actor,
        action="release.manifest.sign", target=value.get("release_id") or value.get("head_sha"),
        at=args.at or value.get("issued_at") or value.get("generated_at_utc"),
        seq=args.seq, prev_hash=args.prev_hash,
    )
    Path(args.output).write_bytes(release.signing_payload_bytes(probe))
    return 0


def seal(args):
    value = _manifest(_read(args.input))
    signature = Path(args.signature).read_text(encoding="ascii").strip()
    if value.get("schema") == release.MANIFEST_SCHEMA:
        signed = release.sign_manifest(
            value, lambda _canonical: signature, actor=args.actor,
            at=args.at, seq=args.seq, prev_hash=args.prev_hash,
        )
    elif value.get("schema") == LEGACY_MANIFEST_SCHEMA:
        # Keep old release assets verifiable as receipts, without giving them
        # v2 admission semantics.  The legacy schema is never promoted here.
        signed = release.seal_record(
            value, lambda _canonical: signature, actor=args.actor,
            action="release.manifest.sign", target=value.get("head_sha"),
            at=args.at or value.get("generated_at_utc"),
            seq=args.seq, prev_hash=args.prev_hash,
        )
    else:
        raise release.ReleaseError("SCHEMA_MISMATCH", "unsupported manifest schema")
    _write(args.output, signed)
    return 0


def release_id(args):
    value = _manifest(_read(args.input))
    print(release.release_id_for(value))
    return 0


def public(args):
    value = release.load_json(Path(args.input).read_bytes(), allow_sensitive=True)
    _write(args.output, release.public_projection(value))
    return 0


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    canonical = commands.add_parser("canonicalize", help="write exact sorted compact JSON bytes")
    canonical.add_argument("input")
    canonical.add_argument("output")
    canonical.set_defaults(func=canonicalize)
    payload = commands.add_parser("signing-payload", help="write exact record+receipt bytes for cosign")
    payload.add_argument("input")
    payload.add_argument("output")
    payload.add_argument("--actor", default="release-sign")
    payload.add_argument("--at")
    payload.add_argument("--seq", type=int, default=1)
    payload.add_argument("--prev-hash", default=release.receipts.GENESIS)
    payload.set_defaults(func=signing_payload)
    sealed = commands.add_parser("seal", help="attach a cosign signature and receipt envelope")
    sealed.add_argument("input")
    sealed.add_argument("signature")
    sealed.add_argument("output")
    sealed.add_argument("--actor", default="release-sign")
    sealed.add_argument("--at")
    sealed.add_argument("--seq", type=int, default=1)
    sealed.add_argument("--prev-hash", default=release.receipts.GENESIS)
    sealed.set_defaults(func=seal)
    identity = commands.add_parser("release-id", help="print idempotent release identity")
    identity.add_argument("input")
    identity.set_defaults(func=release_id)
    projection = commands.add_parser("public", help="write public projection without private records")
    projection.add_argument("input")
    projection.add_argument("output")
    projection.set_defaults(func=public)
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, release.ReleaseError, ValueError) as exc:
        code = exc.code if isinstance(exc, release.ReleaseError) else "IO_ERROR"
        sys.stderr.write("ERROR %s %s\n" % (code, exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
