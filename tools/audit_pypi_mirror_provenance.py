"""Audit the archived PyPI pointer cohort from supplied public metadata only.

No network, install, signing, publication, repository archival or authority decisions.
An attestation subject matching a JSON digest is not cryptographic verification.
"""
from __future__ import annotations
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    from packaging.utils import parse_wheel_filename, parse_sdist_filename
    from packaging.version import Version
except ImportError:
    parse_wheel_filename = parse_sdist_filename = Version = None

PROJECTS = frozenset({"szl", "szl-recall", "szlholdings", "szl-receipts", "szl-receipt-dsse",
                     "szl-re", "szl-lyte-enterprise", "szl-os", "szlabeler", "szl-gui",
                     "szl-khipu-kernels", "szl-frontier-control-plane"})
MAX_BYTES = 2_000_000
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
FILENAME = re.compile(r"[A-Za-z0-9_.+!-]{1,255}")
PROJECT_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?")
def norm(value):
    if type(value) is not str or not PROJECT_NAME.fullmatch(value):
        raise ValueError("PROJECT_NAME_INVALID")
    return re.sub(r"[-_.]+", "-", value).lower()

def _pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("DUPLICATE_JSON_KEY")
        d[k] = v
    return d

def read_observation(path):
    with Path(path).open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("OBSERVATION_TOO_LARGE")
    def reject(_):
        raise ValueError("NONFINITE_JSON")
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=reject)

def repos(values):
    if type(values) is not list or any(type(x) is not str or not REPO.fullmatch(x)
                                      or any(p in (".", "..") for p in x.split("/"))
                                      for x in values):
        raise ValueError("REPOSITORY_CLAIMS_INVALID")
    return {x.lower() for x in values}

def check_project(row):
    if type(row) is not dict or type(row.get("http")) is not str:
        raise ValueError("PROJECT_ROW_INVALID")
    n = norm(row.get("project"))
    if n not in PROJECTS:
        raise ValueError("PROJECT_OUTSIDE_COHORT")
    if row["http"] != "200":
        return {"project": n, "state": "METADATA_UNAVAILABLE_HOLD"}
    allowed = {"project", "http", "version", "normalized_name_match", "requires_python",
               "repository_claims", "file_count", "checked", "files"}
    if set(row) != allowed or row["normalized_name_match"] is not True or type(row["version"]) is not str or not row["version"]:
        return {"project": n, "state": "METADATA_INVALID_HOLD"}
    if Version is None:
        return {"project": n, "state": "FILENAME_PARSER_UNAVAILABLE_HOLD"}
    try:
        version = Version(row["version"])
    except ValueError:
        return {"project": n, "state": "METADATA_INVALID_HOLD"}
    if str(version) != row["version"]:
        return {"project": n, "state": "METADATA_INVALID_HOLD"}
    claims = repos(row["repository_claims"])
    files = row["files"]
    if type(files) is not list or type(row["file_count"]) is not int or type(row["checked"]) is not int or not 1 <= row["file_count"] <= 50 or row["checked"] != len(files) or row["file_count"] != len(files):
        return {"project": n, "state": "FILE_INVENTORY_INCOMPLETE_HOLD"}
    seen = set(); producers = set(); complete = True
    for f in files:
        if type(f) is not dict or set(f) != {"filename","sha256","type","yanked","provenance_http","publishers","subject_match","cryptographic_verification"}:
            raise ValueError("ARTIFACT_ROW_INVALID")
        fn, sha = f["filename"], f["sha256"]
        if type(fn) is not str or not FILENAME.fullmatch(fn) or fn in seen or type(sha) is not str or not DIGEST.fullmatch(sha) or sha == "0"*64:
            return {"project": n, "state": "ARTIFACT_IDENTITY_INVALID_HOLD"}
        # Bind the artifact name and parsed PEP 440 version to this project.
        # A matching attestation subject alone cannot establish that identity.
        try:
            if f["type"] == "bdist_wheel":
                parsed_name, parsed_version, _, _ = parse_wheel_filename(fn)
            elif f["type"] == "sdist":
                parsed_name, parsed_version = parse_sdist_filename(fn)
            else:
                raise ValueError("ARTIFACT_TYPE")
            if parsed_name != n or str(parsed_version) != str(version):
                raise ValueError("ARTIFACT_NAME_VERSION")
        except (TypeError, ValueError):
            return {"project": n, "state": "ARTIFACT_NAME_VERSION_TYPE_HOLD"}
        seen.add(fn)
        if f["yanked"] is not False:
            return {"project": n, "state": "YANKED_OR_UNKNOWN_HOLD"}
        if f["cryptographic_verification"] is not False:
            return {"project": n, "state": "UNSUPPORTED_VERIFICATION_CLAIM_HOLD"}
        if type(f["publishers"]) is not list or f["provenance_http"] != "200" or f["subject_match"] is not True or not f["publishers"]:
            complete = False
            continue
        for p in f["publishers"]:
            if type(p) is not dict or set(p)-{"kind","repository","workflow","environment"} or p.get("kind") != "GitHub" or not isinstance(p.get("repository"), str) or not REPO.fullmatch(p["repository"]) or type(p.get("workflow")) is not str or not p["workflow"]:
                complete = False
                continue
            producers |= repos([p["repository"]])
    if any(not x.startswith("szl-holdings/") for x in claims | producers):
        return {"project": n, "state": "EXTERNAL_SOURCE_CLAIM_HOLD"}
    if not claims:
        return {"project": n, "state": "MISSING_REPOSITORY_CLAIM_HOLD"}
    if len(claims) != 1 or (producers and (claims != producers or len(producers) != 1)):
        return {"project": n, "state": "REPOSITORY_PUBLISHER_MISMATCH_HOLD"}
    if not complete or not producers:
        return {"project": n, "state": "INCOMPLETE_PROVENANCE_HOLD"}
    return {"project": n, "state": "SOURCE_CANDIDATE_UNVERIFIED", "candidate_repository": next(iter(claims))}

def audit(observation):
    if type(observation) is not dict or set(observation) != {"schema","observed_at","projects"} or observation["schema"] != "szl.pypi-mirror-observation/v1" or type(observation["projects"]) is not list or type(observation["observed_at"]) is not str:
        raise ValueError("OBSERVATION_INVALID")
    try:
        observed = datetime.fromisoformat(observation["observed_at"])
        if observed.utcoffset() is None:
            raise ValueError
    except ValueError:
        raise ValueError("OBSERVATION_TIMESTAMP_INVALID") from None
    rows = [check_project(x) for x in observation["projects"]]
    names = [x["project"] for x in rows]
    if len(names) != len(PROJECTS) or set(names) != PROJECTS:
        raise ValueError("COHORT_INCOMPLETE_OR_DUPLICATE")
    rows.sort(key=lambda x: x["project"])
    return {"schema":"szl.pypi-mirror-review/v1","state":"HOLD",
            "release_authority":False,"ownership_verified":False,"archive_authority":False,
            "cryptographic_verification":False,"candidate_count":sum(x["state"]=="SOURCE_CANDIDATE_UNVERIFIED" for x in rows),
            "hold_count":sum(x["state"]!="SOURCE_CANDIDATE_UNVERIFIED" for x in rows),"projects":rows}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("observation");args=p.parse_args()
    try:
        result=audit(read_observation(args.observation))
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        print(json.dumps({"state":"HOLD","reason":"INVALID_OBSERVATION","release_authority":False}))
        return 2
    print(json.dumps(result,sort_keys=True,indent=2))
    return 2  # evidence triage only; cannot authorize a release
if __name__=="__main__":
    raise SystemExit(main())
