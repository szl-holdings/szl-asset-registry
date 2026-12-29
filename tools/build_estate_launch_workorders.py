"""Generate auditable launch workorders, never a release/ownership decision."""
from __future__ import annotations
import argparse,csv,errno,hashlib,json,os,re,secrets,stat,sys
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
OPTIONAL={"root_evidence","workflow_file_count","qualification_note","observed_runtime_stage",
          "observed_role_revision","observed_role_blob_sha"}
MIRROR_HINT="szl.repository-role/mirror-stub-declaration-v1"
GIT_SHA=re.compile(r"[0-9a-f]{40}")

def mirror_declaration(row,kind,rev):
    """Validate an opt-in observation, not a producer or retirement claim."""
    marker=row.get("observed_artifact_hint")==MIRROR_HINT
    source=row.get("observed_role_revision","")
    blob=row.get("observed_role_blob_sha","")
    if not marker and source=="" and blob=="":
        return False
    if (not marker or kind!="github_repository" or not isinstance(source,str)
            or not isinstance(blob,str) or not GIT_SHA.fullmatch(source)
            or set(source)=={"0"} or source!=rev or not GIT_SHA.fullmatch(blob)
            or set(blob)=={"0"}):
        raise ValueError("MIRROR_DECLARATION_INVALID")
    return True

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
        mirror=mirror_declaration(row,kind,rev)
        if archived=="True":
            gates=("PRESERVE_ARCHIVED_HISTORY","CANONICAL_PRODUCER_AND_POINTER_REVIEW","RIGHTS_AND_OWNER")
            disposition="ARCHIVED_REVIEW_ONLY"
        elif mirror:
            gates=("CANONICAL_PRODUCER_AND_POINTER_REVIEW","PRESERVE_REPOSITORY_HISTORY",
                   "IDENTITY_AND_EXACT_SOURCE","RIGHTS_AND_OWNER","INDEPENDENT_REVIEW")
            disposition="MIRROR_REVIEW_ONLY"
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

def _require_private_platform():
    # Only filesystems with verified Linux permission and POSIX ACL semantics.
    # Windows ACLs/network filesystems are not qualified by these checks.
    if (sys.platform != "linux" or not all(hasattr(os, n) for n in
            ("O_NOFOLLOW","O_DIRECTORY","geteuid","fchmod","getxattr","supports_dir_fd"))
            or not {"open","link","unlink","stat"}.issubset({f.__name__ for f in os.supports_dir_fd})):
        raise ValueError("PRIVATE_OUTPUT_PLATFORM_UNSUPPORTED")

def _require_local_fs(fd):
    # fdinfo binds the open descriptor to a mount ID; do not trust a path
    # string or silently assume a network mount implements local POSIX ACLs.
    with open(f"/proc/self/fdinfo/{fd}","r",encoding="ascii") as f:
        ids=[line.split()[1] for line in f if line.startswith("mnt_id:")]
    if len(ids)!=1:
        raise ValueError("PRIVATE_OUTPUT_FILESYSTEM_UNKNOWN")
    with open("/proc/self/mountinfo","r",encoding="utf-8") as f:
        matches=[]
        for line in f:
            before,sep,after=line.partition(" - ")
            if sep and before.split() and before.split()[0]==ids[0] and after.split():
                matches.append(after.split()[0])
    if matches not in [["ext4"],["xfs"],["btrfs"],["tmpfs"],["overlay"]]:
        raise ValueError("PRIVATE_OUTPUT_FILESYSTEM_UNSUPPORTED")

def _require_no_acl(fd, name):
    try:
        os.getxattr(fd,name)
    except OSError as exc:
        if exc.errno == errno.ENODATA:
            return
        raise ValueError("PRIVATE_OUTPUT_ACL_UNVERIFIED") from None
    # Reject all extended/default ACLs rather than interpreting them as private.
    raise ValueError("PRIVATE_OUTPUT_ACL_PRESENT")

def _open_private_parent(path):
    _require_private_platform()
    if not path.name or path.name in (".","..") or ".." in path.parts:
        raise ValueError("PRIVATE_OUTPUT_PATH_INVALID")
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    fd=os.open("/" if path.is_absolute() else ".",flags)
    try:
        parts=path.parent.parts[1:] if path.is_absolute() else path.parent.parts
        for part in parts:
            if part==".":continue
            next_fd=os.open(part,flags,dir_fd=fd)
            os.close(fd);fd=next_fd
        _require_local_fs(fd)
        st=os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o700:
            raise ValueError("PRIVATE_OUTPUT_PARENT_NOT_PRIVATE")
        _require_no_acl(fd,"system.posix_acl_access")
        _require_no_acl(fd,"system.posix_acl_default")
        return fd
    except BaseException:
        os.close(fd)
        raise

def write_owner_private(path,rows):
    """Publish a complete CSV exclusively and report the observed commit state."""
    path=Path(path)
    parent_fd=_open_private_parent(path)
    temp=None; fd=None; failure=None
    committed=False; publication_unknown=False
    cleanup_required=False; durability_unverified=False
    try:
        # Precheck prevents needless writes; final hard-link is the atomic
        # no-replacement operation, including races and symlink destinations.
        try:
            os.stat(path.name,dir_fd=parent_fd,follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError("PRIVATE_OUTPUT_EXISTS")
        candidate=".workorders-"+secrets.token_hex(16)
        fd=os.open(candidate,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,
                   0o600,dir_fd=parent_fd)
        temp=candidate  # only clean up a file successfully created by us
        os.fchmod(fd,0o600)
        st=os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid()
                or stat.S_IMODE(st.st_mode)!=0o600 or st.st_nlink!=1):
            raise ValueError("PRIVATE_OUTPUT_FILE_UNSAFE")
        _require_no_acl(fd,"system.posix_acl_access")
        with os.fdopen(fd,"w",encoding="utf-8-sig",newline="") as f:
            fd=None
            writer=csv.DictWriter(f,fieldnames=list(rows[0]))
            writer.writeheader();writer.writerows(rows)
            f.flush();os.fsync(f.fileno())
        # Same directory, no overwrite, no symlink following. A successful
        # link is the publication boundary: later errors cannot undo it.
        try:
            os.link(temp,path.name,src_dir_fd=parent_fd,dst_dir_fd=parent_fd,follow_symlinks=False)
        except OSError:
            # An I/O failure may leave the syscall outcome uncertain. Read
            # only the destination identity; never reattempt the link.
            try:
                observed=os.stat(path.name,dir_fd=parent_fd,follow_symlinks=False)
            except FileNotFoundError:
                raise
            except OSError:
                publication_unknown=True
            else:
                if (observed.st_dev,observed.st_ino)==(st.st_dev,st.st_ino):
                    committed=True
                else:
                    raise
        else:
            committed=True
    except (OSError,ValueError,TypeError,KeyError,csv.Error) as exc:
        failure=exc
    finally:
        if fd is not None:
            try:os.close(fd)
            except OSError as exc:
                if failure is None:failure=exc
        if temp is not None and not publication_unknown:
            try:os.unlink(temp,dir_fd=parent_fd)
            except FileNotFoundError:pass
            except OSError:cleanup_required=True
        if committed:
            # File bytes were synced prior to publication; directory sync is
            # a separate durability claim. Preserve the complete destination.
            try:os.fsync(parent_fd)
            except OSError:durability_unverified=True
        try:os.close(parent_fd)
        except OSError as exc:
            if committed:durability_unverified=True
            elif failure is None:failure=exc
    if publication_unknown:
        return "PUBLICATION_UNKNOWN_CLEANUP_REQUIRED"
    if committed:
        if cleanup_required and durability_unverified:return "COMMITTED_CLEANUP_AND_DURABILITY_REQUIRED"
        if cleanup_required:return "COMMITTED_CLEANUP_REQUIRED"
        if durability_unverified:return "COMMITTED_DURABILITY_UNVERIFIED"
        return "COMMITTED"
    if cleanup_required:return "REFUSED_CLEANUP_REQUIRED"
    if failure is not None:raise failure
    raise ValueError("PRIVATE_OUTPUT_UNAVAILABLE")

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("owner_inventory");p.add_argument("--owner-private-out",type=Path)
    args=p.parse_args(argv)
    try:
        rows=plan(read_inventory(args.owner_inventory))
    except (OSError,ValueError,TypeError,KeyError,csv.Error):
        print(json.dumps({"state":"HOLD","release_authority":False,"reason":"INVALID_OR_UNAVAILABLE_INVENTORY"}));return 2
    result=aggregate(rows)
    if args.owner_private_out:
        try:
            output_state=write_owner_private(args.owner_private_out,rows)
        except (OSError,ValueError,TypeError,KeyError,csv.Error):
            print(json.dumps({"state":"HOLD","release_authority":False,"reason":"PRIVATE_OUTPUT_REFUSED_OR_UNAVAILABLE",
                              "private_output_state":"REFUSED_OR_UNAVAILABLE","private_output_retry":"REVIEW_REQUIRED"}));return 2
        result["private_output_state"]=output_state
        result["private_output_retry"]="DO_NOT_RETRY_OR_OVERWRITE"
    print(json.dumps(result,indent=2,sort_keys=True));return 2
if __name__=="__main__":raise SystemExit(main())
