"""Offline structural validator for owner-supplied pointer review plans.

This is not source/rights verification, a publisher, or an archive executor.
Only aggregate review counts are printed; no record identities are emitted.
"""
import argparse
import collections
import json
import re

SHA = re.compile(r"[0-9a-f]{40}")
GH = re.compile(r"szl-holdings/[A-Za-z0-9_.-]+")
HF = re.compile(r"SZLHOLDINGS/[A-Za-z0-9_.-]+")
POINTER_ACTIONS = {
    "REVIEW_MODEL_POINTER_FIRST": "model",
    "REVIEW_DATASET_POINTER_SECOND": "dataset",
}
OTHER_ACTIONS = {
    "PRESERVE_ARCHIVE", "HOLD_UNRESOLVED_POINTER",
    "HOLD_PYPI_COMPATIBILITY", "KEEP_APP_UNTIL_RUNTIME_AND_WRITER_PARITY",
    "HOLD_SCOPE_OR_SOURCE", "KEEP_DISTINCT", "KEEP_SHARE_CONTRACT_ONLY",
    "REVIEW_REDIRECT_NOT_ARCHIVE", "HOLD_PRIOR_SCOPE_OR_EVIDENCE",
    "KEEP_SOURCE_PENDING_DEPENDENCY_REVIEW",
}


class InvalidPlan(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise InvalidPlan(code)


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def validate(plan):
    require(isinstance(plan, dict), "PLAN_NOT_OBJECT")
    require(plan.get("schema") == "szl.pointer-consolidation-review/v1", "SCHEMA")
    require(plan.get("audience") == "OWNER_ONLY_CONTAINS_PRIVATE_METADATA", "AUDIENCE")
    rows = plan.get("records")
    require(isinstance(rows, list) and bool(rows), "ROWS")
    ids, names, targets = set(), set(), set()
    counts = collections.Counter()
    for row in rows:
        require(isinstance(row, dict), "ROW")
        rid, repo = row.get("github_id"), row.get("github_repo")
        require(isinstance(rid, str) and rid.isascii() and rid.isdigit()
                and 0 < len(rid) <= 20 and int(rid) > 0 and str(int(rid)) == rid, "GITHUB_ID")
        require(matches(GH, repo), "GITHUB_REPO")
        require(rid not in ids and repo.casefold() not in names, "DUPLICATE_GITHUB")
        ids.add(rid)
        names.add(repo.casefold())
        require(matches(SHA, row.get("head")) and matches(SHA, row.get("tree_sha")), "GITHUB_PIN")
        require(row.get("mutation_allowed") is False, "MUTATION_AUTHORITY")
        require(type(row.get("archived")) is bool, "ARCHIVED_TYPE")
        action = row.get("recommendation")
        require(isinstance(action, str) and action in set(POINTER_ACTIONS) | OTHER_ACTIONS, "ACTION")
        require((action == "PRESERVE_ARCHIVE") == row["archived"], "ARCHIVE_STATE")
        role = row.get("README_role")
        target = row.get("target")
        if action in POINTER_ACTIONS:
            require(not row["archived"] and role == "HF_MIRROR_DECLARED", "POINTER_ROLE")
            require(type(row.get("file_count")) is int and row["file_count"] == 1
                    and row.get("role_counts") == {"documentation": 1}
                    and type(row["role_counts"]["documentation"]) is int, "NOT_DOCUMENTATION_ONLY")
            require(isinstance(target, dict), "TARGET")
            typed_id = target.get("id")
            require(target.get("type") == POINTER_ACTIONS[action] and matches(HF, typed_id), "TYPED_TARGET")
            require(repo.split("/")[1].casefold() == typed_id.split("/")[1].casefold(), "NAME_MISMATCH")
            pins = [target[k] for k in ("revision", "revision_20261224") if k in target]
            require(len(pins) == 1 and matches(SHA, pins[0]), "HF_PIN")
            key = (target["type"], typed_id.casefold())
            require(key not in targets, "DUPLICATE_TARGET")
            targets.add(key)
            require(target.get("producer_verified") is False
                    and target.get("operational_readiness") == "UNKNOWN"
                    and target.get("public_projection_eligible") is False, "UNPROVEN_PROMOTION")
        else:
            require(target is None, "UNEXPECTED_TARGET")
            if role == "HF_MIRROR_DECLARED" and not row["archived"]:
                require(action == "HOLD_UNRESOLVED_POINTER", "POINTER_NOT_CLASSIFIED")
        counts[action] += 1
    # Both full and selected model-only snapshots are review inputs. Recompute counts.
    if "counts" in plan:
        require(isinstance(plan["counts"], dict)
                and all(type(v) is int for v in plan["counts"].values())
                and plan["counts"] == dict(counts), "COUNTS_MISMATCH")
    elif "count" in plan:
        require(type(plan["count"]) is int and plan["count"] == len(rows), "COUNT_MISMATCH")
    else:
        raise InvalidPlan("COUNTS_MISSING")
    return {
        "schema": "szl.pointer-consolidation-structural-result/v1",
        "scope": "REVIEW_ONLY_OWNER_INPUT",
        "rows": len(rows),
        "counts": dict(sorted(counts.items())),
        "archive_authority": False,
        "public_projection_authority": False,
        "producer_or_runtime_verified": False,
    }


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review_plan")
    args = parser.parse_args()
    try:
        with open(args.review_plan, encoding="utf-8") as file:
            result = validate(json.load(file, object_pairs_hook=unique_object))
    except (InvalidPlan, OSError, UnicodeError, json.JSONDecodeError):
        # Do not leak private record values or file paths through error output.
        print("INVALID_REVIEW_PLAN")
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
