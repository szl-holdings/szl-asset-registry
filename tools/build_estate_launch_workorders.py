"""Generate auditable launch workorders, never a release/ownership decision."""
from __future__ import annotations
import argparse,csv,hashlib,json,re,sys
from collections import Counter
from pathlib import Path

KINDS={"github_repository":"szl-holdings","hf_model":"szlholdings","hf_dataset":"szlholdings","hf_space":"szlholdings","hf_kernel":"szlholdings"}
SHARED=("IDENTITY_AND_EXACT_SOURCE","RIGHTS_AND_OWNER","DEPENDENCY_SECURITY","INDEPENDENT_REVIEW")
GATES={
 "github_repository":("SOURCE_ROLE_AND_CONSOLIDATION","REPRODUCIBLE_BUILD","UNIT_INTEGRATION_REGRESSION","CI_REQUIRED_CHECKS","PACKAGE_OR_RUNTIME_PROVENANCE","OPERATOR_RUNBOOK_ROLLBACK","PUBLIC_DOCS_AND_SUPPORT"),
 "hf_model":("ARTIFACT_BYTES_AND_BASE_PIN","TRAINING_LINEAGE_AND_DATA_RIGHTS","HELDOUT_EVAL_BASELINES","SAFETY_LIMITS_AND_CARD","SERVING_CANARY_AND_MONITORING","MODEL_ROLLBACK"),
 "hf_dataset":("DATASET_SCHEMA_AND_BYTES","COLLECTION_RIGHTS_AND_PRIVACY","DEDUP_SPLIT_LEAKAGE","DETERMINISTIC_REPLAY","DATASET_CARD_AND_VERSION","DATASET_ROLLBACK"),
 "hf_space":("SOURCE_HUB_RUNTIME_PARITY","BACKEND_API_AUTH_TESTS","FRONTEND_BROWSER_ACCESSIBILITY","READINESS_AND_SLO","CANARY_AND_ROLLBACK","SPACE_CARD_AND_SUPPORT"),
 "hf_kernel":("SOURCE_BUILD_VARIANT_ABI","IMMUTABLE_ARTIFACT_DIGESTS","NUMERICAL_CORRECTNESS","HARDWARE_COMPATIBILITY_AND_PERFORMANCE","SIGNED_PROVENANCE","KERNEL_CARD_AND_ROLLBACK"),
}
PART=re.compile(r"[A-Za-z0-9_.-]{1,128}")
SHA=re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
REQUIRED={"kind","identity","visibility","revision","archived","observed_artifact_hint","next_gate","production_state"}
OPTIONAL={"root_evidence","workflow_file_count","qualification_note","observed_runtime_stage"}
MAX_ROWS=10000

def read_inventory(path):
    with Path(path).open("r",encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        if reader.fieldnames is None or len(reader.fieldnames)!=len(set(reader.fieldnames)) or not REQUIRED.issubset(reader.fieldnames) or set(reader.fieldnames)-REQUIRED-OPTIONAL:
            raise ValueError("INVENTORY_SCHEMA")
        rows=[]
        for row in reader:
            if len(rows)>=MAX_ROWS or None in row or any(v is None for v in row.values()):
                raise ValueError("INVENTORY_ROW_INVALID")
            rows.append(row)
    if not rows:
        raise ValueError("INVENTORY_EMPTY")
    return rows

def plan(rows):
    result=[]; seen=set()
    for row in rows:
        kind=row.get("kind"); identity=row.get("identity"); vis=row.get("visibility")
        if kind not in KINDS or not isinstance(identity,str) or len(identity.split("/"))!=2:
            raise ValueError("TYPED_ID_INVALID")
        owner,name=identity.split("/")
        if owner.lower()!=KINDS[kind] or not PART.fullmatch(name) or name in (".","..") or vis not in ("public","private","unknown"):
            raise ValueError("TYPED_ID_OUTSIDE_SCOPE")
        key=(kind,identity.lower())
        if key in seen:raise ValueError("DUPLICATE_TYPED_ID")
        seen.add(key)
        rev=row.get("revision")
        if not isinstance(rev,str) or (rev and (not SHA.fullmatch(rev) or set(rev)=={"0"})):
            raise ValueError("REVISION_INVALID")
        archived=row.get("archived")
        if archived not in ("True","False") or (archived=="True" and kind!="github_repository"):
            raise ValueError("ARCHIVE_STATE_INVALID")
        if archived=="True":
            gates=("PRESERVE_ARCHIVED_HISTORY","CANONICAL_PRODUCER_AND_POINTER_REVIEW","RIGHTS_AND_OWNER")
            disposition="ARCHIVED_REVIEW_ONLY"
        else:
            gates=SHARED+GATES[kind]
            disposition="QUALIFICATION_REQUIRED"
        first="EXACT_REVISION_DISCOVERY" if not rev else gates[0]
        if vis=="unknown":
            first="VISIBILITY_AND_OWNER_CONFIRMATION"
        work_id=hashlib.sha256((kind+"\n"+identity.lower()+"\n"+rev).encode()).hexdigest()
        result.append({"workorder_id":work_id,"asset_kind":kind,"asset_id":identity,"visibility":vis,
                       "revision":rev,"disposition":disposition,"next_gate":first,"required_gates":"|".join(gates),
                       "state":"HOLD","evidence_state":"NOT_RUN","release_authority":"false"})
    return sorted(result,key=lambda x:(x["asset_kind"],x["asset_id"].lower()))

def aggregate(rows):
    return {"schema":"szl.estate-launch-workorders/v1","state":"HOLD","release_authority":False,
            "qualified_by_this_tool":0,"workorder_count":len(rows),"by_kind":dict(Counter(x["asset_kind"] for x in rows)),
            "by_disposition":dict(Counter(x["disposition"] for x in rows)),
            "unresolved_revision_count":sum(not x["revision"] for x in rows)}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("owner_inventory");p.add_argument("--owner-private-out",type=Path)
    args=p.parse_args(argv)
    try:
        rows=plan(read_inventory(args.owner_inventory))
        if args.owner_private_out:
            # Never write another file over the original inventory or an existing report.
            with args.owner_private_out.open("x",encoding="utf-8-sig",newline="") as f:
                writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    except (OSError,ValueError,TypeError,KeyError,csv.Error):
        print(json.dumps({"state":"HOLD","release_authority":False,"reason":"INVALID_OR_UNAVAILABLE_INVENTORY"}));return 2
    print(json.dumps(aggregate(rows),indent=2,sort_keys=True));return 2
if __name__=="__main__":raise SystemExit(main())
