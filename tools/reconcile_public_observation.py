"""Offline aggregate-only reconciliation report; supplied visibility is never attested."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re

KINDS = ("models", "datasets", "spaces")
METHODS = ("name", "card", "override", "unmapped")
FAMILIES = {"laptop-lora-training", "candidate-eval-20261104", "run-artifact-store",
            "corpus-benchmark", "marketing-surface", "other"}
ID = re.compile(r"SZLHOLDINGS/[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
VIS_SCHEMA = "szl.public-hub-observation/v1"
REPO_SCHEMA = "szl.public-github-observation/v1"
MAX_BYTES = 8_000_000


class ReconcileError(ValueError):
    pass


def require(test, fixed):
    if not test:
        raise ReconcileError(fixed)


def fields(obj, expected, label):
    require(type(obj) is dict and set(obj) == set(expected), label)


def identity(kind, ident):
    require(type(kind) is str and kind in KINDS and type(ident) is str
            and ID.fullmatch(ident) is not None and ".." not in ident
            and "--" not in ident and not ident.endswith((".", "-", ".git")),
            "invalid typed identity")
    return kind, ident


def repo_name(value):
    require(type(value) is str and REPO.fullmatch(value) is not None,
            "invalid repository name")
    return value


def timestamp(value):
    require(type(value) is str and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value),
            "invalid UTC timestamp")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise ReconcileError("invalid UTC timestamp") from None


def freshness(value, as_of):
    age = (timestamp(as_of) - timestamp(value)).total_seconds()
    require(0 <= age <= 3600, "observation outside freshness window")


def public_set(snapshot, as_of):
    fields(snapshot, ("schema", "observed_at", "source", "complete_types", "rows"),
           "invalid Hub observation shape")
    require(snapshot["schema"] == VIS_SCHEMA and snapshot["source"] == "anonymous_public_typed_list",
            "Hub observation authority not asserted")
    freshness(snapshot["observed_at"], as_of)
    kinds = snapshot["complete_types"]
    require(type(kinds) is list and kinds == list(KINDS), "incomplete typed observation")
    require(type(snapshot["rows"]) is list, "invalid Hub row list")
    seen = set()
    for row in snapshot["rows"]:
        fields(row, ("type", "id", "private"), "invalid Hub observation row")
        key = identity(row["type"], row["id"])
        require(row["private"] is False, "nonpublic or unknown observation")
        require(key not in seen, "duplicate observed typed identity")
        seen.add(key)
    require(seen and {k for k, _ in seen} == set(KINDS), "empty or incomplete typed observation")
    return seen


def public_repos(snapshot, as_of):
    # Optional separate asserted observation; counts can overlap but no names are emitted.
    if snapshot is None:
        return set()
    fields(snapshot, ("schema", "observed_at", "source", "rows"),
           "invalid GitHub observation shape")
    require(snapshot["schema"] == REPO_SCHEMA and snapshot["source"] == "anonymous_public_org_repos",
            "GitHub observation authority not asserted")
    freshness(snapshot["observed_at"], as_of)
    require(type(snapshot["rows"]) is list, "invalid GitHub row list")
    seen = set()
    for row in snapshot["rows"]:
        fields(row, ("name", "private"), "invalid GitHub observation row")
        name = repo_name(row["name"])
        require(row["private"] is False and name not in seen,
                "nonpublic or duplicate repository observation")
        seen.add(name)
    return seen


def existing_index(doc):
    fields(doc, ("generated", "stats", "coverage", "unmapped_family_counts", "assets"),
           "invalid existing map shape")
    require(type(doc["generated"]) is str and type(doc["assets"]) is list, "invalid existing map")
    seen = {}
    for row in doc["assets"]:
        fields(row, ("id", "type", "private", "source_repo", "method", "family"),
               "invalid existing row")
        key = identity(row["type"], row["id"])
        require(type(row["private"]) is bool and type(row["method"]) is str
                and row["method"] in METHODS and type(row["family"]) is str
                and row["family"] in FAMILIES, "invalid existing row semantics")
        if row["method"] == "unmapped":
            require(row["source_repo"] is None, "invalid unmapped row")
        else:
            repo_name(row["source_repo"])
        require(key not in seen, "duplicate existing typed identity")
        seen[key] = row
    # Validate derived counts without copying potentially arbitrary input values.
    stats = Counter(row["method"] for row in seen.values())
    expected_stats = {m: stats[m] for m in METHODS}
    families = Counter(row["family"] for row in seen.values() if row["method"] == "unmapped")
    expected_cov = {"total": len(seen), "mapped": len(seen)-stats["unmapped"],
                    "unmapped": stats["unmapped"]}
    for actual, expected in ((doc["stats"], expected_stats), (doc["coverage"], expected_cov),
                             (doc["unmapped_family_counts"], dict(families))):
        require(type(actual) is dict and set(actual) == set(expected)
                and all(type(actual[k]) is int and actual[k] == v for k,v in expected.items()),
                "existing map count mismatch")
    return seen


def reconcile(snapshot, existing, as_of, github=None):
    """Return aggregate review counts only; no input identity can leave this API."""
    public = public_set(snapshot, as_of)
    asserted_repos = public_repos(github, as_of)
    old = existing_index(existing)
    review = Counter()
    for key in public:
        row = old.get(key)
        if row is None or row["private"]:
            review["new_or_previously_private"] += 1
        elif row["method"] == "unmapped":
            review["legacy_unmapped"] += 1
        elif row["source_repo"] not in asserted_repos:
            review["hints_withheld_unconfirmed_source"] += 1
        else:
            # An asserted public repository list is still not independently
            # verified source identity or permission to disclose the hint.
            review["asserted_source_hint_matches_not_provenance"] += 1
    for key, row in old.items():
        if key not in public:
            review["withheld_old_private_rows" if row["private"] else
                   "withheld_unconfirmed_public_rows"] += 1
    # A valid-looking observation may be forged. Never return an asset-map-shaped
    # object, typed IDs, repository names, source hints, hashes of IDs, or raw rows.
    # The same HOLD envelope is returned by the API, CLI stdout and report file.
    return {
        "schema": "szl.public-reconciliation-hold-report/v2",
        "status": "HOLD",
        "release_admission": "HOLD",
        "observation_origin": "SUPPLIED_OBSERVATION_UNVERIFIED",
        "visibility_now": "NOT_ATTESTED",
        "producer_identity": "NOT_ATTESTED",
        "identifier_output": "DISABLED",
        "counts": {
            "asserted_observed_typed_rows": len(public),
            **{key: review[key] for key in (
                "new_or_previously_private", "legacy_unmapped",
                "hints_withheld_unconfirmed_source",
                "asserted_source_hint_matches_not_provenance",
                "withheld_old_private_rows", "withheld_unconfirmed_public_rows")},
        },
    }


def unique(pairs):
    result = {}
    for k,v in pairs:
        require(k not in result, "duplicate JSON object key")
        result[k]=v
    return result


def load(path):
    with Path(path).open("rb") as f:
        raw=f.read(MAX_BYTES+1)
    require(len(raw)<=MAX_BYTES, "input too large")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ReconcileError("invalid JSON constant")))


class RedactedParser(argparse.ArgumentParser):
    """argparse's default error prints unknown argument tokens and paths."""
    def error(self, _message):
        raise ReconcileError("invalid command arguments")


def main(argv=None):
    p = RedactedParser(prog="reconcile_public_observation", description=__doc__,
                       allow_abbrev=False)
    p.add_argument("--public-observation", required=True)
    p.add_argument("--existing-map", required=True)
    p.add_argument("--as-of", required=True)
    p.add_argument("--public-github-observation")
    p.add_argument("--report-out", help="Optional aggregate HOLD report; never overwrite")
    try:
        a = p.parse_args(argv)
        report = reconcile(load(a.public_observation), load(a.existing_map), a.as_of,
                           load(a.public_github_observation) if a.public_github_observation else None)
        encoded = json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n"
        if a.report_out:
            # No candidate rows exist; report is deliberately incompatible with asset_map.json.
            with Path(a.report_out).open("x", encoding="utf-8") as f:
                f.write(encoded)
    except (OSError, ValueError, TypeError, RecursionError):
        print('{"status":"HOLD","reason":"invalid_or_unavailable_input_or_output"}')
        return 1
    print(encoded, end="")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
