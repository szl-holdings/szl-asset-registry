#!/usr/bin/env python3
"""Build the SZL P2 v2 estate asset catalog (full, local) and its public projection.

Offline. Reads:
  v1 staged catalog  /var/tmp/des-p2-asset-catalog-20261226/catalog.jsonl (+ raw/hf_details.json)
  enrichment         /var/tmp/des-p2-publish-20261226/enrichment/{license_resolution,license_fetch_index,binding_fetch_index}.json
  v2 read-only fetch raw_v2/{github_root_trees,github_key_files,hf_key_files,source_binding_byte_verification}.json
  attachments        /var/tmp/yuh-estate-operational-20261226/attachments/ (33 files)
  HF baseline        /var/tmp/dcin-hf-alignment-20261226/owner_only_live_typed_inventory_20261226.csv (csv_* columns = 627-row Dec 26 CSV census)
Unknown stays "UNKNOWN". Review recommendations are recorded as review metadata only; nothing is archived, retired or deleted.
"""
import json, os, csv, hashlib, collections, copy, datetime

OUT = "/var/tmp/des-p2-v2-20261226"
V1 = "/var/tmp/des-p2-asset-catalog-20261226"
ENR = "/var/tmp/des-p2-publish-20261226/enrichment"
ATT = "/var/tmp/yuh-estate-operational-20261226/attachments"
HFBASE = "/var/tmp/dcin-hf-alignment-20261226/owner_only_live_typed_inventory_20261226.csv"
BIND_PATCH = "/var/tmp/chakana-hold-closure-20261226/inputs/SZL_Registry_Typed_Source_Binding.patch"
REFRESH_PATCH = "/var/tmp/dcin-hf-alignment-20261226/szl_asset_registry_627_refresh.patch"

def sha_file(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()

def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

rows = [json.loads(l) for l in open(os.path.join(V1, "catalog.jsonl"))]
by_id = {r["asset_id"]: r for r in rows}
inputs = {}
def cite(p):
    inputs[p] = sha_file(p)
    return {"path": p, "sha256": inputs[p]}

CITE_V1 = cite(os.path.join(V1, "catalog.jsonl"))

# ---------- licenses ----------
lic_res = json.load(open(os.path.join(ENR, "license_resolution.json")))
lic_idx = {x["asset_id"]: x for x in json.load(open(os.path.join(ENR, "license_fetch_index.json")))}
CITE_LIC = cite(os.path.join(ENR, "license_resolution.json"))
CITE_LICIDX = cite(os.path.join(ENR, "license_fetch_index.json"))
lic_by_id = {x["asset_id"]: x for x in lic_res}

# ---------- bindings ----------
bind_ver = json.load(open(os.path.join(OUT, "raw_v2/source_binding_byte_verification.json")))
CITE_BIND = cite(os.path.join(OUT, "raw_v2/source_binding_byte_verification.json"))
CITE_BINDIDX = cite(os.path.join(ENR, "binding_fetch_index.json"))
bind_by_id = {b["asset_id"]: b for b in bind_ver["bindings"]}

# ---------- key files / trees ----------
gh_trees = json.load(open(os.path.join(OUT, "raw_v2/github_root_trees.json")))
gh_keys = json.load(open(os.path.join(OUT, "raw_v2/github_key_files.json")))
hf_keys = json.load(open(os.path.join(OUT, "raw_v2/hf_key_files.json")))
CITE_TREE = cite(os.path.join(OUT, "raw_v2/github_root_trees.json"))
CITE_GHK = cite(os.path.join(OUT, "raw_v2/github_key_files.json"))
CITE_HFK = cite(os.path.join(OUT, "raw_v2/hf_key_files.json"))
ghk_by = collections.defaultdict(list)
for f in gh_keys["files"]:
    ghk_by[f["asset_id"]].append(f)
hfk_by = collections.defaultdict(dict)
for f in hf_keys["files"]:
    hfk_by[f["asset_id"]][f["path"]] = f
# binding-verified file hashes (observed sha256 where fetched)
bind_file_sha = collections.defaultdict(dict)
for b in bind_ver["bindings"]:
    for c in b["file_checks"]:
        if c.get("observed_sha256"):
            bind_file_sha[b["asset_id"]][c["path"]] = c["observed_sha256"]

hf_details = json.load(open(os.path.join(V1, "raw/hf_details.json")))["details"]
CITE_HFD = cite(os.path.join(V1, "raw/hf_details.json"))
tree_by = {}
kindmap_ep = {"model": "hf_model", "dataset": "hf_dataset", "space": "hf_space", "kernel": "hf_kernel"}
for d in hf_details:
    k = kindmap_ep.get(d["typed_kind"])
    if k is None:
        k = {"models": "hf_model", "datasets": "hf_dataset", "spaces": "hf_space", "kernels": "hf_kernel"}.get(d["endpoint"])
    tree_by[(k, d["id"], d.get("revision"))] = d
    tree_by.setdefault((k, d["id"]), d)

# ---------- attachments ----------
att_index = []
for fn in sorted(os.listdir(ATT)):
    p = os.path.join(ATT, fn)
    att_index.append({"file": fn, "bytes": os.path.getsize(p), "sha256": sha_file(p)})
ATT_SHA = {a["file"]: a["sha256"] for a in att_index}
F03 = "03_a8c67f2611cb.json"; F04 = "04_fa1e0d061995.json"; F06 = "06_e58f7fa07556.csv"
F14 = "14_fea20b659e0d.csv"; F22 = "22_4c81a19c16cd.csv"; F23 = "23_fe9ff0bdb1a1.csv"
rev401 = json.load(open(os.path.join(ATT, F04)))
rev49 = json.load(open(os.path.join(ATT, F03)))
rev401_by_gid = {int(x["github_id"]): x for x in rev401["records"]}
rev49_ids = {int(x["github_id"]) for x in rev49["records"]}
csv06 = {int(x["id"]): x for x in csv.DictReader(open(os.path.join(ATT, F06)))}
csv14 = {int(x["repository_id"]): x for x in csv.DictReader(open(os.path.join(ATT, F14))) if x["repository_id"].isdigit()}
csv14_restricted = sum(1 for x in csv.DictReader(open(os.path.join(ATT, F14))) if not x["repository_id"].isdigit())
csv23 = {"szl-holdings/" + x["repo"]: x for x in csv.DictReader(open(os.path.join(ATT, F23)))}
csv22 = list(csv.DictReader(open(os.path.join(ATT, F22))))

# HF worklist 22 -> typed catalog rows. A 'model' row whose id exists only as a kernel is matched to the kernel row.
hf_typed = {}
for r in rows:
    if r["asset_kind"].startswith("hf_"):
        hf_typed[(r["asset_kind"], r["name"])] = r
wl22 = collections.defaultdict(list)
wl22_stats = collections.Counter()
km = {"model": "hf_model", "dataset": "hf_dataset", "space": "hf_space", "kernel": "hf_kernel"}
for x in csv22:
    k = (km[x["Type"]], x["repo ID"])
    target = None
    if k in hf_typed:
        target = hf_typed[k]["asset_id"]; wl22_stats["matched_typed"] += 1
    elif x["Type"] == "model" and ("hf_kernel", x["repo ID"]) in hf_typed:
        target = hf_typed[("hf_kernel", x["repo ID"])]["asset_id"]; wl22_stats["model_row_matched_to_kernel_typed_row"] += 1
    else:
        wl22_stats["not_in_live_catalog"] += 1
    if target:
        wl22[target].append(x)

# ---------- baseline ----------
inv = list(csv.DictReader(open(HFBASE)))
CITE_HFB = cite(HFBASE)
base_hf = {(x["type"], x["asset_id"]): x for x in inv if x["csv_present"] == "True"}

RECEIPT_SPACE = "hf_space:SZLHOLDINGS/receiptagent-v3-gguf-demo"
RUNTIME_OBS = "2026-12-26T20:56:00+00:00"

def phase_unknown_note(r):
    return r

out_rows = []
stats = collections.Counter()
for src in rows:
    r = copy.deepcopy(src)
    aid = r["asset_id"]

    # licenses
    if aid in lic_by_id:
        x = lic_by_id[aid]
        le = r["license_evidence"]
        assert le["status"] == "FILE_PRESENT_ID_UNKNOWN" and le.get("license_file_git_oid") == x["license_file_git_oid"]
        le["spdx"] = x["resolved_spdx"]
        le["status"] = "DETECTED"
        le["source"] = "LICENSE_file_text_classified" if x["method"] == "fetched_license_text" else "LICENSE_git_blob_oid_equals_classified_apache_2_0_blob"
        le["resolution"] = {
            "method": x["method"],
            "fetched_oid_matches_listed": x["fetched_oid_matches_listed"],
            "license_file_sha256": (lic_idx.get(aid) or {}).get("sha256") or "UNKNOWN",
            "evidence": CITE_LIC,
        }
        stats["license_resolved"] += 1

    # runtime refresh for receiptagent space
    if aid == RECEIPT_SPACE:
        r["runtime_state"] = {
            "state": "RUNNING", "hardware": "cpu-basic", "endpoint": "UNKNOWN",
            "checked_at": RUNTIME_OBS,
            "runtime_sha": "1cfd5bdf4ae6f9d39f9f9f2be1663ebef4be10e9",
            "previous_observation": {"state": src["runtime_state"]["state"], "checked_at": src["runtime_state"]["checked_at"], "revision": src["typed_hub_id_revision"].rsplit("@", 1)[1]},
            "source": "GET https://huggingface.co/api/spaces/SZLHOLDINGS/receiptagent-v3-gguf-demo/runtime (read-only, 2026-12-26 ~3:56 PM ET)",
        }
        r["typed_hub_id_revision"] = "space:SZLHOLDINGS/receiptagent-v3-gguf-demo@1cfd5bdf4ae6f9d39f9f9f2be1663ebef4be10e9"
        r["revision_note"] = "Catalog revision ff28dec8bb884a9117b11755add30e7d4989c09c (1:02 PM ET snapshot) was superseded by 1cfd5bdf4ae6f9d39f9f9f2be1663ebef4be10e9 committed 1:06 PM ET; runtime re-read at the later revision. Artifact listing still describes the snapshot revision."

    # source bindings
    so = r["source_owner"]
    if aid in bind_by_id:
        b = bind_by_id[aid]
        ev = {
            "binding_path": b["binding_path"],
            "binding_file_sha256": b["binding_file_sha256"],
            "binding_file_git_oid": b["binding_file_git_oid"],
            "binding_git_oid_match": b["binding_git_oid_match"],
            "hub_revision": b["hub_revision"],
            "schema": b["schema"],
            "declared_target": b["declared_target"],
            "target_matches_host": b["target_matches_host"],
            "declared_source_repository": b["source_repository"],
            "declared_source_revision": b["source_revision"],
            "files_claimed": len(b["file_checks"]),
            "files_byte_match": b["files_match"],
            "files_byte_mismatch": b["files_mismatch"],
            "files_fetch_failed": b["files_fetch_failed"],
            "verification": CITE_BIND,
        }
        if b["schema"] == "szl.hf-card-source-binding/v1":
            ev["authority_weights"] = b.get("authority_weights")
            ev["publication_eligible"] = b.get("publication_eligible")
            ev["scope"] = "CARD_FILES_ONLY"
        else:
            ev["state"] = b.get("state")
            ev["scope"] = "MANAGED_PUBLICATION_FILES"
        if not b["target_matches_host"]:
            ev["grade"] = "NOT_A_HOST_BINDING_TARGET_NAMES_DIFFERENT_ASSET"
        elif b["files_mismatch"] == 0 and b["files_fetch_failed"] == 0:
            ev["grade"] = "HOST_BINDING_ALL_CLAIMED_FILES_BYTE_MATCH"
        else:
            ev["grade"] = "HOST_BINDING_PARTIAL_BYTE_MATCH_DECLARED_SOURCE_PIN_ONLY"
        # producing_source promotion rule: host match AND every claimed file byte-matches AND binding covers the asset (not card-only).
        promote = b["target_matches_host"] and b["files_mismatch"] == 0 and b["files_fetch_failed"] == 0 and ev["scope"] != "CARD_FILES_ONLY"
        ev["producing_source_promoted"] = bool(promote)
        if promote:
            so["producing_source"] = "%s@%s" % (b["source_repository"], b["source_revision"])
            so["producing_source_evidence"] = "szl-source-binding.json %s at Hub revision %s" % (b["binding_file_sha256"], b["hub_revision"])
        else:
            reasons = []
            if not b["target_matches_host"]:
                reasons.append("binding target names a different asset")
            if ev["scope"] == "CARD_FILES_ONLY":
                reasons.append("card binding covers README/banner only and records authority.weights=false")
            if b["files_mismatch"] or b["files_fetch_failed"]:
                reasons.append("%d claimed file(s) differ from or are absent at the catalogued Hub revision" % (b["files_mismatch"] + b["files_fetch_failed"]))
            so["producing_source_evidence"] = "szl-source-binding.json present (sha256 %s) declaring %s@%s; not promoted: %s." % (b["binding_file_sha256"], b["source_repository"], b["source_revision"], "; ".join(reasons))
        r["source_binding_evidence"] = ev
        stats["binding_rows"] += 1
        stats["binding_" + ev["grade"]] += 1
    else:
        r["source_binding_evidence"] = "NONE_FOUND" if r["asset_kind"].startswith("hf_") else "NOT_APPLICABLE_GITHUB_REPO"

    # artifacts: fill key-file sha256 and add manifest
    a = r["artifacts_and_sha256"]
    if r["asset_kind"] == "github_repo":
        new = [] if a == "UNKNOWN" else list(a)
        for f in ghk_by.get(aid, []):
            entry = {"path": ("README.md" if f["label"] == "readme" else "LICENSE"), "git_oid": f["git_oid"],
                     "size_bytes": f.get("bytes", f.get("listed_bytes")) if f["status"] == "OK" else (f.get("listed_bytes") if f.get("listed_bytes") is not None else "UNKNOWN"),
                     "sha256": f["sha256"] if f["status"] == "OK" and f.get("oid_match") else "UNKNOWN",
                     "digest_kind": "sha256_of_git_blob_content_oid_verified" if f["status"] == "OK" and f.get("oid_match") else "git_blob_sha1_only_sha256_not_computed"}
            new.append(entry)
            if entry["sha256"] != "UNKNOWN":
                stats["gh_keyfile_sha256"] += 1
        r["artifacts_and_sha256"] = new if new else "UNKNOWN"
        t = gh_trees["trees"].get(aid, {})
        rtree = t.get("root_tree_sha1", "UNKNOWN") if t.get("commit") == r["immutable_github_sha"] else "UNKNOWN"
        r["artifact_manifest"] = {
            "kind": "github_default_branch_root_tree",
            "commit_sha1": r["immutable_github_sha"],
            "root_tree_sha1": rtree,
            "manifest_sha256": hashlib.sha256(("git-tree-sha1:" + rtree).encode()).hexdigest() if rtree != "UNKNOWN" else "UNKNOWN",
            "manifest_sha256_method": "SHA-256 of the ASCII string 'git-tree-sha1:' + root tree SHA-1 oid. This is a deterministic digest of the tree identifier, NOT a SHA-256 of file contents.",
            "observed_at": gh_trees["observed_at"],
            "evidence": CITE_TREE,
        }
        if rtree != "UNKNOWN":
            stats["gh_root_tree"] += 1
    elif isinstance(a, list):
        new = []
        for f in a:
            f = dict(f)
            if f["sha256"] == "UNKNOWN":
                k = hfk_by.get(aid, {}).get(f["path"])
                if k and k["status"] == "OK" and k.get("content_matches_listed"):
                    f["sha256"] = k["sha256"]; f["digest_kind"] = "sha256_of_fetched_content_git_oid_verified"
                    stats["hf_keyfile_sha256"] += 1
                elif f["path"] in bind_file_sha.get(aid, {}):
                    f["sha256"] = bind_file_sha[aid][f["path"]]; f["digest_kind"] = "sha256_of_fetched_content_git_oid_verified"
                    stats["hf_binding_file_sha256"] += 1
            new.append(f)
        # license sha from license fetch index
        li = lic_idx.get(aid)
        if li and li.get("sha256"):
            for f in new:
                if f["path"] == "LICENSE" and f["sha256"] == "UNKNOWN" and f.get("git_oid") == li["license_file_git_oid"]:
                    f["sha256"] = li["sha256"]; f["digest_kind"] = "sha256_of_fetched_content_git_oid_verified"
                    stats["hf_license_sha256"] += 1
        r["artifacts_and_sha256"] = new
        rev = r["typed_hub_id_revision"].rsplit("@", 1)[1]
        d = tree_by.get((r["asset_kind"], r["name"], src["typed_hub_id_revision"].rsplit("@", 1)[1])) or tree_by.get((r["asset_kind"], r["name"]))
        if d and d.get("tree") is not None:
            entries = sorted(([t["path"], t["type"], t["oid"], t.get("size"), (t.get("lfs") or {}).get("oid")] for t in d["tree"]), key=lambda e: e[0])
            man = {"hub_revision": d.get("revision"), "entries": entries}
            r["artifact_manifest"] = {
                "kind": "hf_tree_manifest",
                "hub_revision": d.get("revision"),
                "entry_count": len(entries),
                "manifest_sha256": hashlib.sha256(canon(man)).hexdigest(),
                "manifest_sha256_method": "SHA-256 of canonical JSON {hub_revision, entries:[[path,type,git_oid,size,lfs_sha256_or_null],...] sorted by path}. Git blob SHA-1 oids are identifiers inside the manifest; the manifest digest is SHA-256.",
                "revision_matches_row": d.get("revision") == rev,
                "evidence": CITE_HFD,
            }
            stats["hf_manifest"] += 1
        else:
            r["artifact_manifest"] = "UNKNOWN"
    else:
        r["artifact_manifest"] = "UNKNOWN"

    # consolidation reviews / worklists (metadata only)
    cr = {"mutation_allowed": False, "note": "Review metadata only. Recommendations do not authorize archive, retirement, deletion or visibility change."}
    if r["asset_kind"] == "github_repo":
        gid = r["provider_flags"].get("database_id")
        x = rev401_by_gid.get(gid)
        if x:
            tgt = x.get("target")
            cr["pointer_review_401"] = {
                "source": {"path": os.path.join(ATT, F04), "sha256": ATT_SHA[F04]},
                "reviewed_head": x["head"],
                "reviewed_head_equals_catalog_head": x["head"] == r["immutable_github_sha"],
                "readme_role": x["README_role"],
                "tree_sha1_at_reviewed_head": x.get("tree_sha") or "UNKNOWN",
                "file_count": x.get("file_count"),
                "tree_audit_state": x.get("tree_audit_state"),
                "recommendation": x["recommendation"],
                "baseline_visibility": x["visibility"],
                "baseline_archived": x["archived"],
                "target": None if not tgt else {k: tgt.get(k) for k in ("type", "id", "revision_20261224", "visibility_20261224", "current_visibility_20261225", "producer_verified", "operational_readiness")},
                "in_49_model_pointer_queue": gid in rev49_ids,
            }
            stats["gh_in_401_review"] += 1
        else:
            cr["pointer_review_401"] = "NOT_IN_401_REVIEW"
        c6 = csv06.get(gid)
        cr["census_401_csv"] = None if not c6 else {"source": {"path": os.path.join(ATT, F06), "sha256": ATT_SHA[F06]}, "kind": c6["kind"], "readme_status": c6["readme_status"], "deploy": c6["deploy"], "next": c6["next"]}
        c14 = csv14.get(gid)
        cr["inventory_283_csv"] = None if not c14 else {"source": {"path": os.path.join(ATT, F14), "sha256": ATT_SHA[F14]}, "ci_state": c14["ci_state"], "default_head_sha": c14["default_head_sha"]}
        c23 = csv23.get(r["name"])
        cr["role_worklist_280_csv"] = None if not c23 else {"source": {"path": os.path.join(ATT, F23), "sha256": ATT_SHA[F23]}, "family": c23["family"], "provisional_repo_role": c23["provisional_repo_role"], "previous_disposition": c23["previous_disposition"], "priority_or_state": c23["priority_or_state"], "stub_declared": c23["stub_declared"], "mirror_declared": c23["mirror_declared"]}
        cr["baseline_401_membership"] = "IN_BASELINE_401" if x else "NOT_IN_BASELINE_401"
    elif r["asset_kind"] in ("hf_model", "hf_dataset", "hf_space", "hf_kernel"):
        t = {"hf_model": "model", "hf_dataset": "dataset", "hf_space": "space", "hf_kernel": "kernel"}[r["asset_kind"]]
        b = base_hf.get((t, r["name"]))
        if b is None and r["asset_kind"] == "hf_kernel":
            b = base_hf.get(("kernel", r["name"]))
        if b is None:
            cr["baseline_425_membership"] = "NOT_IN_BASELINE_CSV"
        elif b["csv_private"] == "false":
            cr["baseline_425_membership"] = "BASELINE_PUBLIC"
        else:
            cr["baseline_425_membership"] = "BASELINE_PRIVATE"
        if b is not None:
            cr["baseline_revision"] = b["csv_revision"]
            cr["revision_vs_baseline"] = "SAME" if b["csv_revision"] == src["typed_hub_id_revision"].rsplit("@", 1)[1] else "MOVED"
        wl = wl22.get(aid)
        cr["hf_worklist_514_csv"] = None if not wl else [{"source": {"path": os.path.join(ATT, F22), "sha256": ATT_SHA[F22]}, "type": w["Type"], "visibility_evidence": w["visibility evidence"], "classification": w["classification"], "source_binding": w["source_binding"], "acceptance": w["acceptance"]} for w in wl]
        if wl:
            stats["hf_rows_with_worklist_22"] += 1
    else:
        cr["baseline_425_membership"] = "NOT_APPLICABLE_BUCKET"
    r["consolidation_review"] = cr

    # evidence factory phases: no verified per-asset receipts found; keep as-is except P2 note
    ef = r["evidence_factory_vnext"]
    ef["P2"]["evidence"] = "Row present in P2 v2 catalog (staged locally; public projection under registry/p2/ in szl-holdings/szl-asset-registry). Metadata only."
    for p in ("P0", "P1", "P3", "P4", "P5", "P6"):
        assert ef[p]["status"] == "UNKNOWN"
    r["catalog_version"] = "p2-v2"
    out_rows.append(r)

with open(os.path.join(OUT, "catalog.jsonl"), "w") as fh:
    for r in out_rows:
        fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")

json.dump({"attachments": att_index, "inputs": inputs, "wl22_stats": dict(wl22_stats), "stats": dict(stats),
           "csv14_restricted_rows_without_numeric_id": csv14_restricted,
           "patches": {BIND_PATCH: sha_file(BIND_PATCH), REFRESH_PATCH: sha_file(REFRESH_PATCH)}},
          open(os.path.join(OUT, "inputs_index.json"), "w"), indent=1, sort_keys=True)
print(json.dumps(dict(stats), indent=1, sort_keys=True))
print("wl22", dict(wl22_stats))
print("rows", len(out_rows))
