"""SQLite persistence for verified release records and rollback replay.

The tables are an additive migration in the existing registry DB.  This module
never contacts D1 or another remote service.  Callers must supply signature
verifiers and evidence; a database row is not treated as proof by itself.
"""
from __future__ import annotations

import copy
import json
import sqlite3
from functools import wraps

from . import migrate, receipts, release


def connect(db_path):
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize(db_path):
    """Apply the guarded local migration chain; no remote migration is done."""
    migrate.apply(db_path)
    conn = connect(db_path)
    try:
        verify_database(conn)
    finally:
        conn.close()
    return db_path


def _decision_hash(decision):
    body = {key: value for key, value in decision.items() if key != "decision_sha256"}
    return release.sha256_json(body)


def _validate_decision_semantics(decision):
    """Reject rehashed rows whose flags do not describe a valid decision."""
    checks = decision.get("checks")
    if checks is None:
        if decision["qualified"]:
            raise release.ReleaseError(
                "INVALID_DECISION", "qualified decision lacks admission checks",
            )
        return
    if not isinstance(checks, dict) or set(checks) != set(release.ADMISSION_CHECKS):
        raise release.ReleaseError("INVALID_DECISION", "stored decision checks are incomplete")
    if any(not (value is True or value is False or value == "UNKNOWN") for value in checks.values()):
        raise release.ReleaseError("INVALID_DECISION", "stored decision has invalid check values")
    if decision["admit"] != release.admission_formula(checks):
        raise release.ReleaseError("INVALID_DECISION", "stored admit flag violates the eight-check formula")

    semantic_fields = (
        "status", "failure_latched", "hf_readback", "rollback_replay",
        "publication_status", "release_identity_readback_verified",
        "exact_byte_readback_verified",
    )
    if any(field not in decision for field in semantic_fields):
        if decision["qualified"]:
            raise release.ReleaseError(
                "INVALID_DECISION", "qualified decision lacks semantic evidence fields",
            )
        return
    if not isinstance(decision["failure_latched"], bool):
        raise release.ReleaseError("INVALID_DECISION", "stored failure latch is not boolean")
    expected_qualified = (
        decision["status"] == release.PRODUCTION_READY
        and decision["admit"] is True
        and decision["failure_latched"] is False
        and decision["hf_readback"] is True
        and decision["rollback_replay"] is True
        and decision["publication_status"] == "EXACT"
        and decision["release_identity_readback_verified"] is True
        and decision["exact_byte_readback_verified"] is True
    )
    if decision["qualified"] != expected_qualified:
        raise release.ReleaseError(
            "INVALID_DECISION", "stored qualification flags violate decision semantics",
        )


def _decode_decision(row):
    if row is None:
        return None
    try:
        decision = json.loads(row["decision_json"])
    except (TypeError, ValueError) as exc:
        raise release.ReleaseError("INVALID_DECISION", "stored decision is not valid JSON") from exc
    if not isinstance(decision, dict) or not isinstance(decision.get("admit"), bool) \
            or not isinstance(decision.get("qualified"), bool):
        raise release.ReleaseError("INVALID_DECISION", "stored decision has invalid flags")
    expected_hash = _decision_hash(decision)
    valid = (
        decision.get("decision_sha256") == expected_hash
        and row["decision_sha256"] == expected_hash
        and row["release_id"] == decision.get("release_id")
        and row["status"] == decision.get("status")
        and bool(row["admitted"]) == decision["admit"]
        and bool(row["qualified"]) == decision["qualified"]
    )
    if not valid:
        raise release.ReleaseError("INVALID_DECISION", "stored decision row/JSON mismatch")
    _validate_decision_semantics(decision)
    return decision


def _latest_decision(conn, release_id):
    row = conn.execute(
        "SELECT * FROM release_decisions WHERE release_id=? ORDER BY rowid DESC LIMIT 1",
        (release_id,),
    ).fetchone()
    return _decode_decision(row)


def _record_row(conn, release_id):
    return conn.execute(
        "SELECT * FROM release_manifests WHERE release_id=?", (release_id,),
    ).fetchone()


def _signed_from_row(row):
    if row is None:
        return None
    return json.loads(row["signed_record_json"])


def _authenticated_record(row, signature_verifier):
    if row is None:
        return None
    if not callable(signature_verifier):
        raise release.ReleaseError("SIGNATURE_VERIFIER_REQUIRED", "an authenticated record verifier is required")
    try:
        signed = json.loads(row["signed_record_json"])
        record = release.open_signed_record(
            signed, signature_verifier, release.MANIFEST_SCHEMA, kind="manifest",
        )
        prepared = release.prepare_manifest(record)
    except (TypeError, ValueError, release.ReleaseError) as exc:
        if isinstance(exc, release.ReleaseError):
            raise
        raise release.ReleaseError("INVALID_SIGNED_RECORD", "stored signed record is unreadable") from exc
    if row["release_id"] != prepared["release_id"]:
        raise release.ReleaseError(
            "RELEASE_ID_MISMATCH", "stored row key does not match signed release identity", row["release_id"],
        )
    digest = release.manifest_digest(prepared)
    if digest != row["manifest_sha256"] or release.canonical_json(prepared) != row["manifest_json"]:
        raise release.ReleaseError("RECORD_DIGEST_MISMATCH", "stored manifest bytes/digest mismatch")
    return signed, prepared


def _approved_targets(conn, signature_verifier=None):
    if not callable(signature_verifier):
        return set()
    rows = conn.execute(
        """SELECT rm.release_id, rm.manifest_sha256, rm.signed_record_json, rm.manifest_json,
                  rd.decision_json, rd.decision_sha256, rd.status, rd.admitted, rd.qualified
           FROM release_manifests rm
           JOIN release_decisions rd ON rd.release_id=rm.release_id
           WHERE rd.rowid=(SELECT MAX(latest.rowid) FROM release_decisions latest
                           WHERE latest.release_id=rm.release_id)"""
    ).fetchall()
    targets = set()
    for row in rows:
        decision = _decode_decision(row)
        if not decision["qualified"]:
            continue
        _signed, prepared = _authenticated_record(row, signature_verifier)
        if decision.get("manifest_sha256") != row["manifest_sha256"]:
            raise release.ReleaseError("DECISION_BINDING_MISMATCH", "approved decision names different bytes")
        deployment = prepared["deployment"]
        if deployment is None or deployment.get("deployed_revision") is None:
            continue
        targets.add((row["release_id"], row["manifest_sha256"],
                     deployment["target"], deployment["deployed_revision"]))
    return targets


def verify_decision_chain(conn, release_id=None):
    """Recompute decision hashes and per-release previous-decision links."""
    if release_id is None:
        rows = conn.execute("SELECT * FROM release_decisions ORDER BY rowid").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM release_decisions WHERE release_id=? ORDER BY rowid", (release_id,),
        ).fetchall()
    previous = {}
    seen = set()
    for row in rows:
        decision = _decode_decision(row)
        rid = row["release_id"]
        if row["decision_sha256"] in seen:
            raise release.ReleaseError("DUPLICATE_RECORD", "duplicate stored decision")
        seen.add(row["decision_sha256"])
        if previous.get(rid) != row["previous_decision_sha256"]:
            raise release.ReleaseError("DECISION_CHAIN_MISMATCH", "decision previous hash mismatch", rid)
        if decision.get("release_id") != rid:
            raise release.ReleaseError("RELEASE_ID_MISMATCH", "decision release binding mismatch", rid)
        previous[rid] = row["decision_sha256"]
    return True


def _verify_decision_manifest_bindings(conn):
    """Bind every stored decision to the exact manifest row it references."""
    rows = conn.execute(
        """SELECT rd.*, rm.manifest_sha256 AS manifest_row_sha256
           FROM release_decisions rd
           LEFT JOIN release_manifests rm ON rm.release_id=rd.release_id"""
    ).fetchall()
    for row in rows:
        decision = _decode_decision(row)
        if row["manifest_row_sha256"] is None:
            raise release.ReleaseError(
                "DECISION_BINDING_MISMATCH",
                "decision has no referenced manifest row", row["release_id"],
            )
        if decision.get("manifest_sha256") != row["manifest_row_sha256"]:
            raise release.ReleaseError(
                "DECISION_BINDING_MISMATCH",
                "decision names different manifest bytes", row["release_id"],
            )
    return True


def verify_database(conn, signature_verifier=None, require_authentication=False):
    """Check registry/decision chains and, when requested, signed release history."""
    if require_authentication and not callable(signature_verifier):
        raise release.ReleaseError("SIGNATURE_VERIFIER_REQUIRED", "authenticated database verification requires a verifier")
    files = migrate.load_files()
    migrate.check_manifest(files)
    migrate.verify(conn, files)
    chain = receipts.verify_chain(conn)
    if not chain["ok"]:
        raise release.ReleaseError("RECEIPT_CHAIN_MISMATCH", chain["error"])
    verify_decision_chain(conn)
    _verify_decision_manifest_bindings(conn)
    for row in conn.execute("SELECT * FROM release_manifests").fetchall():
        if callable(signature_verifier):
            _authenticated_record(row, signature_verifier)
            continue
        # Structural verification is useful for a local export, but it is not
        # represented as signature authentication.  Approval paths require the
        # authenticated branch above.
        try:
            signed = json.loads(row["signed_record_json"])
            prepared = release.prepare_manifest(signed["record"])
        except (KeyError, TypeError, ValueError, release.ReleaseError) as exc:
            raise release.ReleaseError("INVALID_SIGNED_RECORD", "stored signed record is unreadable") from exc
        if row["release_id"] != prepared["release_id"]:
            raise release.ReleaseError(
                "RELEASE_ID_MISMATCH", "stored row key does not match signed release identity", row["release_id"],
            )
        if release.manifest_digest(prepared) != row["manifest_sha256"] \
                or release.canonical_json(prepared) != row["manifest_json"]:
            raise release.ReleaseError("RECORD_DIGEST_MISMATCH", "stored manifest bytes/digest mismatch")
    return True


def _serialized_write(function):
    """Hold the local write lock across the read/verify/append sequence."""
    @wraps(function)
    def wrapped(conn, *args, **kwargs):
        conn.execute("BEGIN IMMEDIATE")
        try:
            result = function(conn, *args, **kwargs)
        except Exception:
            _rollback(conn)
            raise
        if conn.in_transaction:
            conn.execute("COMMIT")
        return result
    return wrapped


def _begin(conn):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def _rollback(conn):
    if conn.in_transaction:
        conn.execute("ROLLBACK")


@_serialized_write
def record_release(conn, signed_manifest, signed_evidence, *, signature_verifier=None,
                   evidence_signature_verifier=None, authorized_publishers=None,
                   now=None, evidence_ttl_seconds=300, rollback_validator=None,
                   approved_rollback_targets=None, receipt_verifier=None):
    """Verify and append one release observation, idempotently by release ID.

    The signed manifest is authenticated before any row is written.  An exact
    retry is a no-op.  Same-identity volatile-only byte differences return
    PUBLICATION_LAG without an overwrite; stable-content conflicts fail closed.
    """
    # Authenticate the manifest independently so an unsigned/invalid record can
    # never be persisted as an audit record.
    manifest = release.open_signed_record(
        signed_manifest, signature_verifier, release.MANIFEST_SCHEMA, kind="manifest",
    )
    manifest = release.prepare_manifest(manifest)
    release_id = manifest["release_id"]
    digest = release.manifest_digest(manifest)
    intended_manifest_json = release.canonical_json(manifest)
    existing = _record_row(conn, release_id)
    if existing is not None and existing["manifest_sha256"] == digest \
            and existing["manifest_json"] != intended_manifest_json:
        raise release.ReleaseError(
            "EXACT_BYTE_CONFLICT", "same digest has different canonical manifest bytes", release_id,
        )
    previous = _latest_decision(conn, release_id)
    if approved_rollback_targets is None:
        approved_rollback_targets = _approved_targets(conn, signature_verifier)
    decision = release.verify_admission(
        signed_manifest, signed_evidence,
        signature_verifier=signature_verifier,
        evidence_signature_verifier=evidence_signature_verifier,
        authorized_publishers=authorized_publishers,
        now=now,
        evidence_ttl_seconds=evidence_ttl_seconds,
        rollback_validator=rollback_validator,
        approved_rollback_targets=approved_rollback_targets,
        previous=previous,
        receipt_verifier=receipt_verifier,
    )
    if decision.get("release_id") != release_id or decision.get("manifest_sha256") != digest:
        raise release.ReleaseError("DECISION_BINDING_MISMATCH", "decision does not match signed manifest")
    if decision.get("decision_sha256") != _decision_hash(decision):
        raise release.ReleaseError("INVALID_DECISION", "verifier returned an invalid decision hash")
    if existing is not None and existing["manifest_sha256"] != digest:
        existing_manifest = json.loads(existing["manifest_json"])
        if release.release_identity_bytes(existing_manifest) != release.release_identity_bytes(manifest):
            raise release.ReleaseError(
                "STABLE_CONTENT_CONFLICT", "same release identity has different stable content", release_id,
            )
        differences = release.publication_differences(existing_manifest, manifest)
        allowed_volatile = set(release.VOLATILE_IDENTITY_FIELDS) | {"hub_files", "runtime"}
        if not differences or any(item["field"] not in allowed_volatile for item in differences):
            raise release.ReleaseError(
                "STABLE_CONTENT_CONFLICT", "non-volatile content differs under one release identity", release_id,
            )
        if decision.get("status") == release.DENIED or decision.get("failure_latched"):
            return {"status": "DENIED", "release_id": release_id,
                    "existing_manifest_sha256": existing["manifest_sha256"],
                    "intended_manifest_sha256": digest, "decision": decision}
        lag_decision = copy.deepcopy(decision)
        lag_decision["status"] = release.HOLD
        lag_decision["admit"] = False
        lag_decision["qualified"] = False
        lag_decision["failure_latched"] = False
        lag_decision["publication_status"] = "PUBLICATION_LAG"
        lag_decision["publication_complete"] = False
        lag_decision["publication_differences"] = copy.deepcopy(differences)
        lag_decision["release_identity_readback_verified"] = True
        lag_decision["exact_byte_readback_verified"] = False
        lag_decision["hf_readback"] = "UNKNOWN"
        lag_decision["checks"] = copy.deepcopy(decision.get("checks", {}))
        lag_decision["checks"]["artifacts_match"] = "UNKNOWN"
        lag_decision["reasons"] = sorted(set(lag_decision.get("reasons", []) + ["PUBLICATION_LAG"]))
        lag_decision["decision_sha256"] = _decision_hash(lag_decision)
        return {
            "status": "PUBLICATION_LAG", "release_id": release_id,
            "existing_manifest_sha256": existing["manifest_sha256"],
            "intended_manifest_sha256": digest,
            "publication_complete": False,
            "publication_differences": differences,
            "decision": lag_decision,
        }
    created_at = decision.get("evaluated_at") or receipts.utcnow()
    try:
        _begin(conn)
        if existing is None:
            conn.execute(
                "INSERT INTO release_manifests (release_id,manifest_sha256,signed_record_json,manifest_json,created_at) "
                "VALUES (?,?,?,?,?)",
                (release_id, digest, release.canonical_json(signed_manifest),
                 intended_manifest_json, created_at),
            )
        # A repeated identical observation is a no-op.  A new observation is
        # append-only and goes through the same failure-latching merge above.
        if previous is not None and previous.get("decision_sha256") == decision.get("decision_sha256"):
            conn.execute("COMMIT")
            return {"status": "already_recorded", "release_id": release_id,
                    "manifest_sha256": digest, "decision_sha256": decision["decision_sha256"]}
        previous_hash = previous.get("decision_sha256") if previous else None
        conn.execute(
            "INSERT INTO release_decisions (decision_sha256,release_id,previous_decision_sha256,decision_json,status,admitted,qualified,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (decision["decision_sha256"], release_id, previous_hash,
             release.canonical_json(decision), decision["status"],
             int(bool(decision["admit"])), int(bool(decision["qualified"])), created_at),
        )
        conn.execute("COMMIT")
        return {"status": "recorded", "release_id": release_id, "manifest_sha256": digest,
                "decision_sha256": decision["decision_sha256"], "decision": decision}
    except Exception:
        _rollback(conn)
        raise


# Explicit alias for callers that use save/verify terminology.
save_verified_record = record_release


def get_latest_decision(conn, release_id):
    return _latest_decision(conn, release_id)


def get_approved_manifest(conn, release_id, signature_verifier=None):
    """Return an approved record only after signature, row-key, and row/JSON verification."""
    row = _record_row(conn, release_id)
    decision = _latest_decision(conn, release_id)
    if row is None or decision is None or not decision.get("qualified"):
        return None
    if decision.get("manifest_sha256") != row["manifest_sha256"]:
        raise release.ReleaseError("DECISION_BINDING_MISMATCH", "approved decision names different bytes")
    signed, _prepared = _authenticated_record(row, signature_verifier)
    return {"signed_record": signed, "decision": decision,
            "manifest_sha256": row["manifest_sha256"]}


def public_release(conn, release_id, signature_verifier=None):
    """Read-only public projection; unauthenticated records are not released."""
    row = _record_row(conn, release_id)
    if row is None:
        return None
    decision = _latest_decision(conn, release_id)
    if not callable(signature_verifier):
        return {"release": None, "decision": decision, "verified": False}
    _signed, prepared = _authenticated_record(row, signature_verifier)
    if decision is not None and decision.get("manifest_sha256") != row["manifest_sha256"]:
        raise release.ReleaseError(
            "DECISION_BINDING_MISMATCH", "public decision names different manifest bytes", release_id,
        )
    return {
        "release": release.public_projection(prepared),
        "decision": decision,
        "verified": True,
    }


@_serialized_write
def replay_rollback(conn, release_id, signed_evidence=None, *, signature_verifier=None,
                    evidence_signature_verifier=None, authorized_publishers=None,
                    now=None, evidence_ttl_seconds=300, rollback_validator=None,
                    approved_rollback_targets=None, receipt_verifier=None):
    """Replay a previously approved manifest without deploying or overwriting it.

    With no evidence argument this verifies the approved signed record, its
    latest qualifying decision, target binding, and both database hash chains.
    With signed evidence it additionally re-runs admission for the target and
    requires a qualifying replay before recording the rollback observation.
    """
    verify_database(conn, signature_verifier, require_authentication=True)
    current_row = _record_row(conn, release_id)
    if current_row is None:
        raise release.ReleaseError("RELEASE_NOT_FOUND", "current release is not recorded", release_id)
    current_signed, current_manifest = _authenticated_record(current_row, signature_verifier)
    target_ref = current_manifest["rollback_target"]
    if target_ref is None:
        raise release.ReleaseError("ROLLBACK_TARGET_UNKNOWN", "current release has no rollback target")
    target = get_approved_manifest(conn, target_ref["release_id"], signature_verifier)
    if target is None:
        raise release.ReleaseError("ROLLBACK_NOT_APPROVED", "rollback target is not currently approved")
    if target["manifest_sha256"] != target_ref["manifest_sha256"]:
        raise release.ReleaseError("ROLLBACK_DIGEST_MISMATCH", "rollback target digest differs")
    target_manifest = release.prepare_manifest(release.open_signed_record(
        target["signed_record"], signature_verifier, release.MANIFEST_SCHEMA, kind="manifest",
    ))
    if release.manifest_digest(target_manifest) != target_ref["manifest_sha256"]:
        raise release.ReleaseError("ROLLBACK_DIGEST_MISMATCH", "rollback target bytes differ")
    target_deployment = target_manifest["deployment"]
    if target_deployment is None or any(
            target_deployment.get(key) != target_ref[key]
            for key in ("deployed_revision",)) \
            or target_deployment.get("target") != target_ref["deployment_target"]:
        raise release.ReleaseError("ROLLBACK_TARGET_MISMATCH", "rollback deployment binding differs")

    replay_decision = None
    if signed_evidence is not None:
        if approved_rollback_targets is None:
            approved_rollback_targets = _approved_targets(conn, signature_verifier)
        replay_decision = release.verify_admission(
            target["signed_record"], signed_evidence,
            signature_verifier=signature_verifier,
            evidence_signature_verifier=evidence_signature_verifier,
            authorized_publishers=authorized_publishers,
            now=now,
            evidence_ttl_seconds=evidence_ttl_seconds,
            rollback_validator=rollback_validator,
            approved_rollback_targets=approved_rollback_targets,
            receipt_verifier=receipt_verifier,
        )
        if not replay_decision.get("qualified"): 
            raise release.ReleaseError("ROLLBACK_REPLAY_FAILED", "target did not re-qualify", release_id)
        if replay_decision.get("manifest_sha256") != target_ref["manifest_sha256"]:
            raise release.ReleaseError("ROLLBACK_DIGEST_MISMATCH", "replayed bytes differ")

    replay = {
        "schema": "szl.release-rollback-replay/v1",
        "release_id": release_id,
        "target_release_id": target_ref["release_id"],
        "target_manifest_sha256": target_ref["manifest_sha256"],
        "database_compatible": True,
        "replay_status": "VERIFIED_APPROVED_RECORD" if replay_decision is None else "REQUALIFIED",
        "decision": replay_decision,
    }
    rollback_id = "rb-" + release.sha256_json({
        "release_id": release_id, "target_release_id": target_ref["release_id"],
        "target_manifest_sha256": target_ref["manifest_sha256"],
        "replay_sha256": release.sha256_json(replay),
    })[:24]
    created_at = receipts.utcnow()
    try:
        _begin(conn)
        existing = conn.execute(
            "SELECT 1 FROM release_rollbacks WHERE rollback_id=?", (rollback_id,),
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO release_rollbacks (rollback_id,release_id,target_release_id,target_manifest_sha256,replay_json,created_at) "
                "VALUES (?,?,?,?,?,?)",
                (rollback_id, release_id, target_ref["release_id"], target_ref["manifest_sha256"],
                 release.canonical_json(replay), created_at),
            )
        conn.execute("COMMIT")
    except Exception:
        _rollback(conn)
        raise
    return {"rollback_id": rollback_id, "release_id": release_id,
            "target_release_id": target_ref["release_id"],
            "target_manifest_sha256": target_ref["manifest_sha256"],
            "database_compatible": True, "replay": replay}
