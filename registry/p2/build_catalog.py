#!/usr/bin/env python3
"""Build the SZL P2 authoritative estate asset catalog from read-only snapshots in ./raw.

Inputs (raw/, all fetched read-only on 2026-12-26):
  github_repos.json, github_detail_graphql.json, hf_details.json, hf_*_anon.json,
  hf_buckets_HF_TOKEN_SZL.json, asset_map_legacy_20261127.json
Outputs: catalog.jsonl, summary.json
Unknown stays "UNKNOWN". No network access; rerun raw/enumerate.py and raw/fetch_details.py to refresh snapshots.
"""
import json, os, collections, datetime

BASE = "/var/tmp/des-p2-asset-catalog-20261226"
RAW = os.path.join(BASE, "raw")
DEF_SRC = "/var/tmp/ayni-release-admission-vnext-20261226/LEDGER.md (Ayni, Evidence Factory vNext P0-P6 program ledger, observed 2026-12-26 12:52 PM ET)"
PHASES = {
    "P0": "A11oy governed operator lifecycle & execution evidence",
    "P1": "Release train, merge groups & release barrier",
    "P2": "Estate Registry (authoritative GH + HF catalog)",
    "P3": "Model/Data/Kernel Factory (pinned lineage, frozen evals, kernel ABI/perf gates)",
    "P4": "Full-stack typed API, PG migrations/outbox/fenced jobs, distinct UI states + E2E",
    "P5": "Cloudflare sole ingress/canary/entitlement-settlement ledger + PyPI trusted publishing / PEP 740",
    "P6": "Frontier Research Loop (leader benchmarks, preregistered hypotheses, Quartet roles)",
}
GATE = "BLOCKED: retirement requires a proven replacement, a reviewed dependency map, preserved published ID and historical artifacts, and Stephen's named approval. No mass delete."

def load(n):
    return json.load(open(os.path.join(RAW, n)))

gh = load("github_repos.json")
ghd = load("github_detail_graphql.json")
hf = load("hf_details.json")
buckets = load("hf_buckets_HF_TOKEN_SZL.json")
legacy = load("asset_map_legacy_20261127.json")
GH_OBS = gh["observed_at"]
GHD_OBS = ghd["observed_at"]
HF_OBS = hf["observed_at"]

legacy_by_id = {a["id"]: a for a in legacy["assets"]}
legacy_inbound = collections.defaultdict(list)
for a in legacy["assets"]:
    if a.get("source_repo"):
        legacy_inbound[a["source_repo"].split("/")[-1].lower()].append({"asset": a["id"], "type": a.get("type"), "method": a.get("method"), "grade": "legacy_hint_not_producer_proof"})

def ef(kind, row_note):
    out = {"definition_source": DEF_SRC}
    for p, scope in PHASES.items():
        if p == "P2":
            out[p] = {"scope": scope, "status": "CATALOGED_METADATA_ONLY", "evidence": row_note}
        elif p == "P3" and kind in ("hf_model", "hf_dataset", "hf_kernel"):
            out[p] = {"scope": scope, "status": "UNKNOWN", "evidence": "Pinned Hub revision and file digests recorded where available; lineage, frozen eval and kernel ABI/perf gates not verified by this catalog."}
        else:
            out[p] = {"scope": scope, "status": "UNKNOWN", "evidence": "No per-asset evidence for this phase was collected by the P2 catalog."}
    return out

rows = []

# ---------------- GitHub ----------------
for r in gh["repos"]:
    full = r["nameWithOwner"]
    d = ghd["detail"].get(full) or {}
    dbr = r.get("defaultBranchRef") or {}
    sha = ((dbr.get("target") or {}).get("oid")) or "UNKNOWN"
    li = r.get("licenseInfo") or {}
    spdx = li.get("spdxId")
    licfile = d.get("lic") or d.get("licmd") or d.get("lictxt") or d.get("copying")
    if spdx and spdx != "NOASSERTION":
        lic = {"spdx": spdx, "source": "github_licenseInfo_default_branch", "status": "DETECTED"}
    elif spdx == "NOASSERTION":
        lic = {"spdx": "NOASSERTION", "source": "github_licenseInfo_default_branch", "status": "DETECTED_NOASSERTION"}
    elif licfile:
        lic = {"spdx": "UNKNOWN", "source": "license_file_present_not_identified", "status": "FILE_PRESENT_ID_UNKNOWN"}
    else:
        lic = {"spdx": "UNKNOWN", "source": "none_detected", "status": "UNKNOWN"}
    lic["license_file_present"] = bool(licfile) if d else "UNKNOWN"
    lic["license_file_git_oid"] = (licfile or {}).get("oid")
    # artifacts: GitHub release assets with provider sha256 digests (latest 5 releases)
    arts = []
    rel = d.get("releases") or {}
    for rn in rel.get("nodes", []):
        for a in rn["releaseAssets"]["nodes"]:
            dg = a.get("digest") or ""
            arts.append({"path": f"release:{rn['tagName']}/{a['name']}", "sha256": dg.split(":", 1)[1] if dg.startswith("sha256:") else "UNKNOWN", "size_bytes": a.get("size", "UNKNOWN"), "git_oid": None, "digest_kind": "github_release_asset_digest" if dg.startswith("sha256:") else "UNKNOWN"})
    artifacts = arts if arts else "UNKNOWN"
    note = "GitHub release assets from the 5 most recent releases, digests as reported by GitHub." if arts else "No release assets observed in the 5 most recent releases; repository file digests not computed."
    if rel.get("totalCount", 0) > 5:
        note += f" Repository has {rel['totalCount']} releases; older releases not enumerated."
    # checks
    tgt = ((d.get("defaultBranchRef") or {}).get("target")) or {}
    roll = tgt.get("statusCheckRollup")
    if roll:
        checks = []
        run_ids = []
        for c in roll["contexts"]["nodes"]:
            if c.get("__typename") == "CheckRun":
                wr = ((c.get("checkSuite") or {}).get("workflowRun")) or {}
                checks.append({"name": c.get("name"), "status": c.get("status"), "conclusion": c.get("conclusion"), "workflow": (wr.get("workflow") or {}).get("name"), "workflow_run_id": wr.get("databaseId")})
                if wr.get("databaseId"): run_ids.append(wr["databaseId"])
            else:
                checks.append({"name": c.get("context"), "status": c.get("state"), "conclusion": c.get("state")})
        bt = {"status": roll["state"], "source": "github_graphql_statusCheckRollup_on_default_branch_head", "run_id": ",".join(str(x) for x in sorted(set(run_ids))) or "UNKNOWN", "conclusion": roll["state"], "checked_at": GHD_OBS, "checks": checks}
        if roll["contexts"]["totalCount"] > len(roll["contexts"]["nodes"]):
            bt["source"] += f" (contexts truncated: {roll['contexts']['totalCount']} total)"
    else:
        bt = {"status": "UNKNOWN", "source": "no_status_checks_on_default_branch_head" if d else "detail_not_fetched", "run_id": "UNKNOWN", "conclusion": "UNKNOWN", "checked_at": GHD_OBS}
    inbound = legacy_inbound.get(r["name"].lower())
    rows.append({
        "asset_id": f"github_repo:{full}",
        "asset_kind": "github_repo",
        "name": full,
        "visibility": (r.get("visibility") or "UNKNOWN").lower(),
        "source_owner": {"provider_owner": (r.get("owner") or {}).get("login") or "UNKNOWN", "producing_source": full, "producing_source_evidence": "GitHub repository is the code authority (szl-asset-registry DESIGN.md: GitHub repo alignment = authority)."},
        "immutable_github_sha": sha,
        "typed_hub_id_revision": "UNKNOWN",
        "license_evidence": lic,
        "artifacts_and_sha256": artifacts,
        "artifacts_note": note,
        "build_test_results": bt,
        "runtime_state": {"state": "UNKNOWN", "hardware": "UNKNOWN", "endpoint": "UNKNOWN", "checked_at": GH_OBS},
        "retirement_dependency_map": {
            "lifecycle_state": "ARCHIVED" if r.get("isArchived") else "PRESENT",
            "preserve_published_id": True,
            "proven_replacement": None,
            "inbound_dependents": inbound if inbound else "UNKNOWN",
            "outbound_dependencies": "UNKNOWN",
            "dependency_review_status": "NOT_REVIEWED",
            "retirement_gate": GATE,
        },
        "evidence_factory_vnext": ef("github_repo", "Row present in staged P2 catalog with default-branch HEAD SHA; catalog not yet published to a canonical repo."),
        "provider_flags": {"archived": r.get("isArchived"), "disabled": r.get("isDisabled"), "fork": r.get("isFork"), "default_branch": dbr.get("name") or "UNKNOWN", "head_committed_at": (dbr.get("target") or {}).get("committedDate") or "UNKNOWN", "pushed_at": r.get("pushedAt"), "releases_total": rel.get("totalCount", "UNKNOWN"), "database_id": r.get("databaseId")},
        "observed_at": GH_OBS,
    })

# ---------------- Hugging Face ----------------
anon_spaces = {x["id"] for x in load("hf_spaces_anon.json")}
for d in hf["details"]:
    info = d.get("info") or {}
    kind = {"model": "hf_model", "kernel": "hf_kernel", "dataset": "hf_dataset", "space": "hf_space"}[d["typed_kind"]]
    tprefix = d["typed_kind"]
    rid = d["id"]
    rev = info.get("sha") or d.get("revision") or ""
    typed = f"{tprefix}:{rid}@{rev}" if len(rev) == 40 else "UNKNOWN"
    private = bool(info.get("private", d.get("private")))
    cd = info.get("cardData") if isinstance(info.get("cardData"), dict) else {}
    cl = cd.get("license")
    tags = [t.split(":", 1)[1] for t in info.get("tags", []) if isinstance(t, str) and t.startswith("license:")]
    tree = d.get("tree") or []
    licfile = next((f for f in tree if f.get("type") == "file" and f["path"].upper() in ("LICENSE", "LICENSE.MD", "LICENSE.TXT")), None)
    lname = cd.get("license_name")
    if isinstance(cl, list):
        lic = {"spdx": "+".join(cl), "source": "hf_cardData.license", "status": "DECLARED_MULTIPLE"}
    elif cl and cl != "other":
        lic = {"spdx": cl, "source": "hf_cardData.license", "status": "DETECTED"}
    elif cl == "other":
        lic = {"spdx": "other", "source": "hf_cardData.license", "status": "DECLARED_OTHER"}
    elif tags:
        lic = {"spdx": tags[0], "source": "hf_tag_license", "status": "DETECTED"}
    elif licfile:
        lic = {"spdx": "UNKNOWN", "source": "LICENSE_file_present_not_parsed", "status": "FILE_PRESENT_ID_UNKNOWN"}
    else:
        lic = {"spdx": "UNKNOWN", "source": "none_declared", "status": "UNKNOWN"}
    lic["license_file_present"] = bool(licfile) if d.get("tree") is not None else "UNKNOWN"
    lic["license_file_git_oid"] = (licfile or {}).get("oid")
    lic["license_name"] = lname if isinstance(lname, str) else None
    arts = []
    if d.get("tree") is not None:
        for f in tree:
            if f.get("type") != "file": continue
            lfs = f.get("lfs") or {}
            oid = lfs.get("oid")
            arts.append({"path": f["path"], "sha256": oid if oid and len(oid) == 64 else "UNKNOWN", "size_bytes": f.get("size", "UNKNOWN"), "git_oid": f.get("oid"), "digest_kind": "lfs_sha256" if oid else "git_blob_sha1_only_sha256_not_computed"})
        artifacts = arts
        note = f"HF tree at revision {rev}; sha256 is the LFS object id where the file is LFS-stored, otherwise UNKNOWN (git blob SHA-1 recorded as git_oid)."
    else:
        artifacts = "UNKNOWN"; note = "Tree not fetched."
    if d["endpoint"] == "spaces":
        rt = d.get("runtime") or {}
        hw = (rt.get("hardware") or {})
        rs = {"state": rt.get("stage") or "UNKNOWN", "hardware": hw.get("current") or "UNKNOWN", "endpoint": "UNKNOWN", "checked_at": HF_OBS}
    else:
        rs = {"state": "UNKNOWN", "hardware": "UNKNOWN", "endpoint": "UNKNOWN", "checked_at": HF_OBS}
    lg = legacy_by_id.get(rid)
    hint = {"source_repo": lg.get("source_repo"), "method": lg.get("method"), "family": lg.get("family"), "grade": "legacy_hint_not_producer_proof", "snapshot": "asset_map.json @ b9f90200 (generated 2026-11-27)"} if lg else None
    out_dep = [{"github_repo_hint": lg["source_repo"], "grade": "legacy_hint_not_producer_proof"}] if lg and lg.get("source_repo") else "UNKNOWN"
    flags = {"private": private, "gated": info.get("gated", "UNKNOWN"), "disabled": info.get("disabled", "UNKNOWN"), "last_modified": info.get("lastModified") or "UNKNOWN", "hub_id": info.get("_id"), "list_sha": d.get("list_sha"), "revision_moved_between_list_and_detail": bool(d.get("list_sha") and rev and d.get("list_sha") != rev)}
    if d["endpoint"] == "spaces":
        flags["sdk"] = info.get("sdk", "UNKNOWN")
        flags["listed_by_anonymous_list_api"] = rid in anon_spaces
    if kind == "hf_model" and info.get("library_name"):
        flags["library_name"] = info.get("library_name")
    rows.append({
        "asset_id": f"{kind}:{rid}",
        "asset_kind": kind,
        "name": rid,
        "visibility": "private" if private else "public",
        "source_owner": {"provider_owner": info.get("author") or rid.split("/")[0], "producing_source": "UNKNOWN", "producing_source_evidence": "No verified source binding (szl-source-binding.json pin or PEP 740 attestation) checked for this asset; legacy hints are discovery metadata only.", "legacy_source_hint": hint},
        "immutable_github_sha": "UNKNOWN",
        "typed_hub_id_revision": typed,
        "license_evidence": lic,
        "artifacts_and_sha256": artifacts,
        "artifacts_note": note,
        "build_test_results": {"status": "UNKNOWN", "source": "no_build_or_test_receipt_collected_for_hub_asset", "run_id": "UNKNOWN", "conclusion": "UNKNOWN", "checked_at": HF_OBS},
        "runtime_state": rs,
        "retirement_dependency_map": {
            "lifecycle_state": "PRESENT",
            "preserve_published_id": True,
            "proven_replacement": None,
            "inbound_dependents": "UNKNOWN",
            "outbound_dependencies": out_dep,
            "dependency_review_status": "NOT_REVIEWED",
            "retirement_gate": GATE,
        },
        "evidence_factory_vnext": ef(kind, "Row present in staged P2 catalog with typed Hub ID and immutable revision; catalog not yet published to a canonical repo."),
        "provider_flags": flags,
        "observed_at": HF_OBS,
    })

for b in buckets:
    bid = b["id"]
    rows.append({
        "asset_id": f"hf_bucket:{bid}",
        "asset_kind": "hf_bucket",
        "name": bid,
        "visibility": "private" if b.get("private") else "public",
        "source_owner": {"provider_owner": b.get("author") or "SZLHOLDINGS", "producing_source": "UNKNOWN", "producing_source_evidence": "Bucket listing only; producing source not verified.", "legacy_source_hint": None},
        "immutable_github_sha": "UNKNOWN",
        "typed_hub_id_revision": "UNKNOWN",
        "license_evidence": {"spdx": "UNKNOWN", "source": "not_collected_for_buckets", "status": "UNKNOWN", "license_file_present": "UNKNOWN", "license_file_git_oid": None, "license_name": None},
        "artifacts_and_sha256": "UNKNOWN",
        "artifacts_note": f"Bucket listing reports totalFiles={b.get('totalFiles')} size={b.get('size')}; per-file digests not fetched. Buckets have no git revision.",
        "build_test_results": {"status": "UNKNOWN", "source": "not_applicable_or_not_collected", "run_id": "UNKNOWN", "conclusion": "UNKNOWN", "checked_at": HF_OBS},
        "runtime_state": {"state": "UNKNOWN", "hardware": "UNKNOWN", "endpoint": "UNKNOWN", "checked_at": HF_OBS},
        "retirement_dependency_map": {"lifecycle_state": "PRESENT", "preserve_published_id": True, "proven_replacement": None, "inbound_dependents": "UNKNOWN", "outbound_dependencies": "UNKNOWN", "dependency_review_status": "NOT_REVIEWED", "retirement_gate": GATE},
        "evidence_factory_vnext": ef("hf_bucket", "Row present in staged P2 catalog (bucket listing metadata only)."),
        "provider_flags": {"private": b.get("private"), "total_files": b.get("totalFiles"), "size": b.get("size"), "updated_at": b.get("updatedAt"), "hub_id": b.get("_id")},
        "observed_at": HF_OBS,
    })

rows.sort(key=lambda x: (x["asset_kind"], x["asset_id"].lower()))
ids = [x["asset_id"] for x in rows]
assert len(ids) == len(set(ids)), "duplicate asset_id"

import jsonschema
schema = json.load(open(os.path.join(BASE, "schema.json")))
v = jsonschema.Draft202012Validator(schema)
errors = []
for x in rows:
    for e in v.iter_errors(x):
        errors.append((x["asset_id"], e.message[:200]))
if errors:
    print("SCHEMA ERRORS", len(errors), errors[:10]); raise SystemExit(1)

with open(os.path.join(BASE, "catalog.jsonl"), "w") as f:
    for x in rows:
        f.write(json.dumps(x, sort_keys=True) + "\n")

# ---------------- summary ----------------
def cnt(pred, subset=None):
    return sum(1 for x in (subset if subset is not None else rows) if pred(x))

by_kind = collections.Counter(x["asset_kind"] for x in rows)
ghr = [x for x in rows if x["asset_kind"] == "github_repo"]
hfr = [x for x in rows if x["asset_kind"].startswith("hf_")]
hf_git = [x for x in hfr if x["asset_kind"] != "hf_bucket"]
pub_hf = [x for x in hf_git if x["visibility"] == "public"]
anon_space_count = len(anon_spaces)

def field_cov(subset):
    files = [a for x in subset if isinstance(x["artifacts_and_sha256"], list) for a in x["artifacts_and_sha256"]]
    return {
        "rows": len(subset),
        "immutable_github_sha_known": cnt(lambda x: x["immutable_github_sha"] != "UNKNOWN", subset),
        "typed_hub_id_revision_known": cnt(lambda x: x["typed_hub_id_revision"] != "UNKNOWN", subset),
        "producing_source_known": cnt(lambda x: x["source_owner"]["producing_source"] != "UNKNOWN", subset),
        "license_status": dict(collections.Counter(x["license_evidence"]["status"] for x in subset)),
        "license_evidence_present": cnt(lambda x: x["license_evidence"]["status"] != "UNKNOWN", subset),
        "artifacts_listed": cnt(lambda x: isinstance(x["artifacts_and_sha256"], list), subset),
        "artifacts_unknown": cnt(lambda x: x["artifacts_and_sha256"] == "UNKNOWN", subset),
        "rows_with_at_least_one_sha256": cnt(lambda x: isinstance(x["artifacts_and_sha256"], list) and any(a["sha256"] != "UNKNOWN" for a in x["artifacts_and_sha256"]), subset),
        "artifact_files_total": len(files),
        "artifact_files_with_sha256": sum(1 for a in files if a["sha256"] != "UNKNOWN"),
        "build_test_status": dict(collections.Counter(x["build_test_results"]["status"] for x in subset)),
        "build_test_known": cnt(lambda x: x["build_test_results"]["status"] != "UNKNOWN", subset),
        "runtime_state": dict(collections.Counter(x["runtime_state"]["state"] for x in subset)),
        "runtime_known": cnt(lambda x: x["runtime_state"]["state"] != "UNKNOWN", subset),
        "retirement_map_present": cnt(lambda x: isinstance(x["retirement_dependency_map"], dict), subset),
        "retirement_inbound_known": cnt(lambda x: x["retirement_dependency_map"]["inbound_dependents"] != "UNKNOWN", subset),
        "retirement_outbound_known": cnt(lambda x: x["retirement_dependency_map"]["outbound_dependencies"] != "UNKNOWN", subset),
        "lifecycle_state": dict(collections.Counter(x["retirement_dependency_map"]["lifecycle_state"] for x in subset)),
        "visibility": dict(collections.Counter(x["visibility"] for x in subset)),
    }

ef_roll = {}
for p in PHASES:
    ef_roll[p] = {"scope": PHASES[p], "status_counts": dict(collections.Counter(x["evidence_factory_vnext"][p]["status"] for x in rows))}

summary = {
    "schema": "szl.p2-estate-catalog-summary/v1",
    "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    "snapshot_observed_at": {"github_list": GH_OBS, "github_detail": GHD_OBS, "hf_detail": HF_OBS},
    "non_claim": "Metadata counts and catalog rows are not evidence of training, evaluation, or operation.",
    "rows_total": len(rows),
    "rows_by_kind": dict(by_kind),
    "schema_validation": {"rows_validated": len(rows), "errors": 0},
    "github": {
        "live_total": len(ghr),
        "live_active_not_archived": cnt(lambda x: not x["provider_flags"]["archived"], ghr),
        "live_archived": cnt(lambda x: x["provider_flags"]["archived"], ghr),
        "live_public": cnt(lambda x: x["visibility"] == "public", ghr),
        "live_private": cnt(lambda x: x["visibility"] == "private", ghr),
        "baseline_total": 401, "baseline_active": 249,
    },
    "huggingface": {
        "live_public_models_excluding_kernels": cnt(lambda x: x["asset_kind"] == "hf_model" and x["visibility"] == "public"),
        "live_public_kernels": cnt(lambda x: x["asset_kind"] == "hf_kernel" and x["visibility"] == "public"),
        "live_public_models_endpoint_including_kernels": cnt(lambda x: x["asset_kind"] in ("hf_model", "hf_kernel") and x["visibility"] == "public"),
        "live_public_datasets": cnt(lambda x: x["asset_kind"] == "hf_dataset" and x["visibility"] == "public"),
        "live_public_spaces_by_visibility_flag": cnt(lambda x: x["asset_kind"] == "hf_space" and x["visibility"] == "public"),
        "live_public_spaces_anonymous_list_endpoint": anon_space_count,
        "live_public_buckets": cnt(lambda x: x["asset_kind"] == "hf_bucket" and x["visibility"] == "public"),
        "live_all_visibility": {k: by_kind.get(k, 0) for k in ("hf_model", "hf_kernel", "hf_dataset", "hf_space", "hf_bucket")},
        "live_private": {k: cnt(lambda x, k=k: x["asset_kind"] == k and x["visibility"] == "private") for k in ("hf_model", "hf_kernel", "hf_dataset", "hf_space", "hf_bucket")},
        "baseline_public": {"models": 161, "datasets": 165, "spaces": 85, "kernels": 14, "total": 425},
    },
    "coverage_all": field_cov(rows),
    "coverage_by_kind": {k: field_cov([x for x in rows if x["asset_kind"] == k]) for k in sorted(by_kind)},
    "evidence_factory_vnext_rollup": ef_roll,
    "revision_moved_between_list_and_detail": [x["name"] for x in hfr if x["provider_flags"].get("revision_moved_between_list_and_detail")],
}
json.dump(summary, open(os.path.join(BASE, "summary.json"), "w"), indent=2, sort_keys=True)
print(json.dumps({k: summary[k] for k in ("rows_total", "rows_by_kind", "github", "huggingface")}, indent=1))
print(json.dumps(summary["coverage_all"], indent=1))
