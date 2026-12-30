"""Compare model workorders and owner observations, emitting only aggregate counts.

Run from the checkout with python -m tools.reconcile_model_producers. This is
an offline consistency check. It cannot verify signatures or admit releases.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re

from registry_db.source_binding import HEX40, HEX64, github_asset_id, nonzero_hex, typed_hf_id
from tools.audit_producer_provenance import AuditHold, _parse_strict_bytes


LIMIT = 8 * 1024 * 1024
ROLES = {"training", "evaluation", "derivative", "publication", "reference"}
IDENTITY = {
    "model_id", "revision", "role", "visibility", "source_visibility",
    "repository", "repository_id", "executed_commit", "artifact_form",
    "artifact_path", "artifact_sha256", "receipt_sha256", "receipt_git_blob",
    "executed_base_revision", "corpus_sha256", "scorer_sha256",
}


def require(value, reason):
    if not value:
        raise AuditHold(reason)


def bound_input(pair):
    path, expected = pair
    with Path(path).open("rb") as handle:
        raw = handle.read(LIMIT + 1)
    require(len(raw) <= LIMIT and hashlib.sha256(raw).hexdigest() == expected, "INPUT_DIGEST_OR_SIZE")
    result = _parse_strict_bytes(raw)
    require(type(result) is dict, "OBJECT_REQUIRED")
    return result


def model(row, name="model_id"):
    require(type(row) is dict and typed_hf_id("model", row.get(name)) is not None
            and nonzero_hex(row.get("revision"), HEX40), "MODEL_IDENTITY")
    return row[name], row["revision"]


def inventory(orders, private, public):
    require(orders.get("schema") == "szl-dojo-model-qualification-workorders/v1"
            and orders.get("owner_only") is True, "OWNER_WORKORDERS")
    work = orders.get("workorders")
    require(type(work) is list and work and type(orders.get("model_count")) is int
            and len(work) == orders["model_count"], "INCOMPLETE_ORDERS")
    expected, actions = {}, Counter()
    for row in work:
        rid, rev = model(row, "id")
        require(rid.casefold() not in expected, "DUPLICATE_ORDER")
        require(row.get("production_ready") is False and row.get("training_authorized") is False
                and row.get("live_metadata_verified") is True, "UNEXPECTED_ADMISSION")
        tasks = row.get("required_actions")
        require(type(tasks) is list and len(tasks) == 7
                and all(type(task) is str and re.fullmatch("[A-Z_]{1,100}", task) for task in tasks)
                and len(set(tasks)) == 7 and {"VERIFY_RIGHTS", "VERIFY_RUNTIME_AND_RESOURCE_LEASE"} <= set(tasks),
                "WORKORDER_ACTIONS")
        expected[rid.casefold()] = (rid, rev)
        actions.update(tasks)
    require(orders.get("counts") == dict(actions)
            and all(type(n) is int for n in orders["counts"].values()), "COUNT_DRIFT")
    require(private.get("owner_only") is True and public.get("owner_only", False) is False
            and type(public.get("private_source_hint_count")) is int
            and public["private_source_hint_count"] == 0, "VISIBILITY")
    seen, hints = {}, 0
    for visibility, audit in (("private", private), ("public", public)):
        rows = audit.get("rows")
        require(type(rows) is list and type(audit.get("planned")) is int
                and len(rows) == audit["planned"] and audit.get("producer_proof_count") == 0
                and type(audit["producer_proof_count"]) is int, "AUDIT_TOTALS")
        declarations = 0
        for row in rows:
            pair = model(row)
            require(expected.get(pair[0].casefold()) == pair, "REVISION_OR_MODEL_DRIFT")
            require(pair not in seen, "DUPLICATE_AUDIT_IDENTITY")
            require(row.get("state") == "METADATA_VERIFIED" and row.get("producer_binding_verified") is False,
                    "UNSUPPORTED_PROOF")
            if visibility == "private":
                require(row.get("scope") == "OWNER_ONLY", "VISIBILITY")
            else:
                require("scope" not in row or row["scope"] == "PUBLIC", "VISIBILITY")
            refs = row.get("source_repo_declarations")
            require(type(refs) is list and type(row.get("source_revision_fields")) is list, "INVALID_HINTS")
            for ref in refs:
                require(type(ref) is dict and (visibility != "public" or
                        ref.get("source_visibility") == "public"), "SOURCE_VISIBILITY")
            declarations += bool(refs)
            seen[pair] = visibility
        require(type(audit.get("source_repo_declared_count")) is int
                and declarations == audit["source_repo_declared_count"], "DECLARATION_TOTALS")
        hints += declarations
    require(len(seen) == len(expected), "INCOMPLETE_AUDITS")
    return seen, hints, sum(actions.values())


def index(doc, schema, population, now):
    require(doc.get("schema") == schema and doc.get("owner_only") is True
            and type(doc.get("rows")) is list and doc["rows"], "EVIDENCE_SCHEMA")
    observed = schema == "szl.producer-observations/v1"
    fields = {"observed_at", "integrity", "signer", "rights", "independent_review"} if observed else {"disposition"}
    out, receipts = {}, set()
    for row in doc["rows"]:
        pair = model(row)
        require(set(row) == IDENTITY | fields and pair in population, "EVIDENCE_SCOPE")
        require(row["visibility"] == population[pair] and row["source_visibility"] in ("public", "private")
                and (population[pair] == "private" or row["source_visibility"] == "public"), "SOURCE_VISIBILITY")
        role = row["role"]
        require(isinstance(role, str) and role in ROLES and github_asset_id(row["repository"])
                and type(row["repository_id"]) is int and row["repository_id"] > 0
                and nonzero_hex(row["executed_commit"], HEX40), "EXECUTION_IDENTITY")
        require(row["artifact_form"] in ("adapter", "merged", "quantized", "weights", "numeric", "reference")
                and isinstance(row["artifact_path"], str)
                and all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) and part not in (".", "..")
                        for part in row["artifact_path"].split("/")), "ARTIFACT_IDENTITY")
        require(nonzero_hex(row["artifact_sha256"], HEX64) and nonzero_hex(row["receipt_sha256"], HEX64)
                and nonzero_hex(row["receipt_git_blob"], HEX40), "DIGEST_SHAPE")
        for field, pattern, needed in (
            ("corpus_sha256", HEX64, role in ("training", "evaluation")),
            ("scorer_sha256", HEX64, role == "evaluation"),
            ("executed_base_revision", HEX40, role == "derivative" or
             (role in ("training", "evaluation") and row["artifact_form"] in ("adapter", "merged", "quantized"))),
        ):
            require((not needed and row[field] is None) or nonzero_hex(row[field], pattern), "MISSING_ROLE_PIN")
        key = pair + (role, row["artifact_form"], row["artifact_path"])
        require(key not in out and row["receipt_sha256"] not in receipts, "AMBIGUOUS_BINDING")
        receipts.add(row["receipt_sha256"])
        if observed:
            stamp = row["observed_at"]
            require(type(stamp) is str and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp),
                    "OBSERVATION_TIME")
            ts = datetime.fromisoformat(stamp[:-1] + "+00:00")
            require(timedelta(0) <= now - ts < timedelta(hours=24), "STALE_OR_FUTURE_OBSERVATION")
            require(row["integrity"] == "HASH_VERIFIED"
                    and row["signer"] in ("UNVERIFIED", "EMBEDDED_KEY_VALID", "TRUST_ANCHOR_VALID")
                    and row["rights"] in ("HOLD", "REVIEWED")
                    and row["independent_review"] in ("HOLD", "REVIEWED"), "OBSERVATION_STATE")
        else:
            require(row["disposition"] == "HOLD", "RELEASE_CLAIM")
        out[key] = row
    return out


def reconcile(orders, private, public, *, declarations=None, observations=None, now=None):
    population, hints, tasks = inventory(orders, private, public)
    counts = Counter(population.values())
    comparison, unresolved = Counter(), Counter()
    require((declarations is None) == (observations is None), "PAIRED_INPUTS_REQUIRED")
    if declarations is not None:
        now = now or datetime.now(timezone.utc)
        claims = index(declarations, "szl.producer-declarations/v1", population, now)
        observed = index(observations, "szl.producer-observations/v1", population, now)
        require(claims.keys() == observed.keys(), "ROLE_OR_VARIANT_MISMATCH")
        for key, claim in claims.items():
            record = observed[key]
            require(all(claim[k] == record[k] for k in IDENTITY), "BINDING_CONTRADICTION")
            comparison[claim["role"]] += 1
            for field, value in (("signer", "TRUST_ANCHOR_VALID"), ("rights", "REVIEWED"),
                                 ("independent_review", "REVIEWED")):
                if record[field] != value:
                    unresolved[field] += 1
    return {
        "schema": "szl.model-producer-comparison/v1", "owner_only": True,
        "private_models": counts["private"], "public_models": counts["public"],
        "models": len(population), "required_actions": tasks, "card_hints": hints,
        "matching_records_by_role": dict(comparison), "unresolved_observations": dict(unresolved),
        "evaluation_state": "COMPARED_ONLY" if comparison["evaluation"] else "ABSENT",
        "producer_verified_total": 0, "production_state": "HOLD",
        "training_authorized": False, "publication_authorized": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("orders", "private", "public", "declarations", "observations"):
        parser.add_argument("--" + name, nargs=2, metavar=("PATH", "SHA256"),
                            required=name not in ("declarations", "observations"))
    args = parser.parse_args(argv)
    try:
        result = reconcile(**{key: bound_input(pair) for key, pair in vars(args).items() if pair})
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        print(json.dumps({"status": "HOLD", "reason": "INVALID_OR_INCONSISTENT_INPUT"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
