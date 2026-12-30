import contextlib,copy,csv,errno,importlib.util,io,json,os,pathlib,stat,tempfile,unittest
from unittest.mock import patch
p=pathlib.Path(__file__).resolve().parents[1]/"tools/build_estate_launch_workorders.py"
ROOT=p.parents[1]
s=importlib.util.spec_from_file_location("workorders",p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
def row(kind="hf_model",name="SZLHOLDINGS/test",revision="a"*40,vis="public",archived="False"):
 return {"kind":kind,"identity":name,"revision":revision,"visibility":vis,"archived":archived}
def mirror_row(kind="github_repository",revision="a"*40,vis="private",archived="False"):
 r=row(kind=kind,name="szl-holdings/synthetic-mirror" if kind=="github_repository" else "SZLHOLDINGS/synthetic-mirror",revision=revision,vis=vis,archived=archived)
 r.update(observed_artifact_hint=m.MIRROR_HINT,observed_role_revision=revision,observed_role_blob_sha="b"*40)
 return r
class MirrorDeclarationTests(unittest.TestCase):
 def test_exact_declaration_stays_hold_and_does_not_claim_producer(self):
  p=m.plan([mirror_row()])[0]
  self.assertEqual(p["disposition"],"MIRROR_REVIEW_ONLY")
  self.assertEqual(p["next_gate"],"CANONICAL_PRODUCER_AND_POINTER_REVIEW")
  self.assertIn("PRESERVE_REPOSITORY_HISTORY",p["required_gates"])
  self.assertNotIn("REPRODUCIBLE_BUILD",p["required_gates"])
  self.assertEqual((p["state"],p["evidence_state"],p["release_authority"]),("HOLD","NOT_RUN","false"))
 def test_freeform_and_name_not_authority(self):
  r=row("github_repository","szl-holdings/synthetic-mirror")
  r.update(observed_artifact_hint="Mirror stub for HF",observed_role_revision="",observed_role_blob_sha="")
  self.assertEqual(m.plan([r])[0]["disposition"],"QUALIFICATION_REQUIRED")
 def test_unqualified_marker_and_partial_fields_refused(self):
  for field in ("observed_role_revision","observed_role_blob_sha","observed_artifact_hint"):
   r=mirror_row();r.pop(field)
   with self.subTest(field=field):self.assertRaisesRegex(ValueError,"MIRROR_DECLARATION_INVALID",m.plan,[r])
 def test_stale_or_invalid_observation_refused(self):
  for field,value in (("observed_role_revision","c"*40),("observed_role_blob_sha","0"*40),("observed_role_blob_sha","main"),("observed_role_blob_sha","b"*64)):
   r=mirror_row();r[field]=value
   with self.subTest(field=field,value=value):self.assertRaisesRegex(ValueError,"MIRROR_DECLARATION_INVALID",m.plan,[r])
 def test_non_github_role_refused(self):
  self.assertRaisesRegex(ValueError,"MIRROR_DECLARATION_INVALID",m.plan,[mirror_row(kind="hf_model")])
 def test_archive_and_visibility_still_precede_review(self):
  self.assertEqual(m.plan([mirror_row(archived="True")])[0]["disposition"],"ARCHIVED_REVIEW_ONLY")
  self.assertEqual(m.plan([mirror_row(vis="unknown")])[0]["next_gate"],"VISIBILITY_AND_OWNER_CONFIRMATION")
 def test_owner_entrypoint_aggregate_and_private_output(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   path=pathlib.Path(d)/"in.csv";output=pathlib.Path(d)/"out.csv"
   fields=sorted(m.REQUIRED|{"observed_role_revision","observed_role_blob_sha"})
   r={k:"synthetic" for k in fields};r.update(mirror_row())
   with path.open("w",encoding="utf-8",newline="") as f:
    w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerow(r)
   capture=io.StringIO()
   with contextlib.redirect_stdout(capture):
    self.assertEqual(m.main([str(path),"--owner-private-out",str(output)]),2)
   result=json.loads(capture.getvalue())
   self.assertEqual(result["by_disposition"],{"MIRROR_REVIEW_ONLY":1})
   self.assertEqual(result["qualified_by_this_tool"],0)
   self.assertFalse(result["release_authority"])
   self.assertNotIn("synthetic-mirror",capture.getvalue())
   self.assertNotIn("b"*40,capture.getvalue())
   self.assertEqual(result["private_output_state"],"COMMITTED")
   self.assertEqual(stat.S_IMODE(output.stat().st_mode),0o600)
   with output.open(encoding="utf-8-sig",newline="") as f:
    p=next(csv.DictReader(f));self.assertEqual(p["state"],"HOLD")
    self.assertEqual(p["disposition"],"MIRROR_REVIEW_ONLY")
class Tests(unittest.TestCase):
 def test_ordinary_model_not_operational(self):
  p=m.plan([row()])[0];self.assertEqual(p["state"],"HOLD");self.assertIn("HELDOUT_EVAL_BASELINES",p["required_gates"]);self.assertEqual(p["release_authority"],"false")
 def test_archived_preserve_not_build(self):
  p=m.plan([row("github_repository","szl-holdings/mirror",archived="True")])[0];self.assertEqual(p["disposition"],"ARCHIVED_REVIEW_ONLY");self.assertNotIn("REPRODUCIBLE_BUILD",p["required_gates"])
 def test_private_never_in_aggregate(self):
  result=m.aggregate(m.plan([row(name="SZLHOLDINGS/private-synthetic",vis="private")]))
  self.assertNotIn("private-synthetic",str(result));self.assertFalse(result["release_authority"])
 def test_same_name_different_type_allowed(self):
  self.assertEqual(len(m.plan([row(),row("hf_dataset")])),2)
 def test_duplicate_typed_case_rejected(self):
  self.assertRaises(ValueError,m.plan,[row(),row(name="SZLHOLDINGS/TEST")])
 def test_org_metadata_repository_dot_name(self):
  self.assertEqual(m.plan([row("github_repository","szl-holdings/.github")])[0]["asset_id"],"szl-holdings/.github")
 def test_foreign_org_denied(self):
  self.assertRaises(ValueError,m.plan,[row(name="other/test")])
 def test_missing_revision_first(self):
  self.assertEqual(m.plan([row(revision="")])[0]["next_gate"],"EXACT_REVISION_DISCOVERY")
 def test_malformed_hash_denied(self):
  self.assertRaises(ValueError,m.plan,[row(revision="main")])
 def test_zero_hash_denied(self):
  self.assertRaises(ValueError,m.plan,[row(revision="0"*40)])
 def test_unknown_visibility_first(self):
  self.assertEqual(m.plan([row(vis="unknown")])[0]["next_gate"],"VISIBILITY_AND_OWNER_CONFIRMATION")
 def test_dataset_rights_and_leakage(self):
  p=m.plan([row("hf_dataset")])[0];self.assertIn("COLLECTION_RIGHTS_AND_PRIVACY",p["required_gates"]);self.assertIn("DEDUP_SPLIT_LEAKAGE",p["required_gates"])
 def test_kernel_numerical_and_abi(self):
  p=m.plan([row("hf_kernel")])[0];self.assertIn("SOURCE_BUILD_VARIANT_ABI",p["required_gates"]);self.assertIn("NUMERICAL_CORRECTNESS",p["required_gates"])
 def test_space_backend_frontend(self):
  p=m.plan([row("hf_space")])[0];self.assertIn("FRONTEND_BROWSER_ACCESSIBILITY",p["required_gates"]);self.assertIn("BACKEND_API_AUTH_TESTS",p["required_gates"])
 def test_hf_archival_not_inferred(self):
  self.assertRaises(ValueError,m.plan,[row(archived="True")])
 def test_reject_csv_formula_identity(self):
  self.assertRaises(ValueError,m.plan,[row(name="SZLHOLDINGS/=evil")])
 def test_owner_private_actual_csv_restrictive_umask_independent(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   p=pathlib.Path(d)/"report.csv";old=os.umask(0)
   try:self.assertEqual(m.write_owner_private(p,m.plan([row(name="SZLHOLDINGS/synthetic-private",vis="private")])),"COMMITTED")
   finally:os.umask(old)
   self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o600)
   self.assertEqual(p.stat().st_uid,os.geteuid())
   with p.open(encoding="utf-8-sig",newline="") as f:
    rr=list(csv.DictReader(f));self.assertEqual(rr[0]["asset_id"],"SZLHOLDINGS/synthetic-private")
   self.assertEqual([x.name for x in pathlib.Path(d).iterdir()],["report.csv"])
 def test_private_out_refuses_existing_and_symlink(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   p=pathlib.Path(d)/"exists.csv";p.write_text("preserve");q=pathlib.Path(d)/"link.csv";q.symlink_to(p)
   for target in (p,q):
    with self.assertRaises(FileExistsError):m.write_owner_private(target,m.plan([row()]))
   self.assertEqual(p.read_text(),"preserve");self.assertTrue(q.is_symlink())
 def test_private_out_refuses_symlink_parent_and_permissive_parent(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   parent=pathlib.Path(d);actual=parent/"actual";actual.mkdir(mode=0o700);link=parent/"link";link.symlink_to(actual,target_is_directory=True)
   with self.assertRaises(OSError):m.write_owner_private(link/"bad.csv",m.plan([row()]))
   actual.chmod(0o755)
   with self.assertRaisesRegex(ValueError,"PARENT_NOT_PRIVATE"):m.write_owner_private(actual/"bad.csv",m.plan([row()]))
   self.assertFalse((actual/"bad.csv").exists())
 def test_private_out_rejects_unverified_platform_acl_and_fs(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   p=pathlib.Path(d)/"report.csv"
   with patch.object(m.sys,"platform","win32"):
    with self.assertRaisesRegex(ValueError,"PLATFORM_UNSUPPORTED"):m.write_owner_private(p,m.plan([row()]))
   with patch.object(m.os,"getxattr",side_effect=OSError(errno.ENOTSUP,"unverified")):
    with self.assertRaisesRegex(ValueError,"ACL_UNVERIFIED"):m.write_owner_private(p,m.plan([row()]))
   with patch.object(m.os,"getxattr",return_value=b"acl"):
    with self.assertRaisesRegex(ValueError,"ACL_PRESENT"):m.write_owner_private(p,m.plan([row()]))
   with patch.object(m,"_require_local_fs",side_effect=ValueError("PRIVATE_OUTPUT_FILESYSTEM_UNSUPPORTED")):
    with self.assertRaisesRegex(ValueError,"FILESYSTEM_UNSUPPORTED"):m.write_owner_private(p,m.plan([row()]))
   self.assertFalse(p.exists());self.assertEqual(list(pathlib.Path(d).iterdir()),[])
 def test_owner_private_write_failure_never_creates_target(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   p=pathlib.Path(d)/"report.csv"
   with patch.object(m.os,"fsync",side_effect=OSError("synthetic write failure")):
    with self.assertRaises(OSError):m.write_owner_private(p,m.plan([row()]))
   self.assertEqual(list(pathlib.Path(d).iterdir()),[])
 def test_post_commit_cleanup_failure_reported_truthfully(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   parent=pathlib.Path(d);p=parent/"report.csv";f=parent/"in.csv"
   fields=sorted(m.REQUIRED);r={k:"synthetic" for k in fields};r.update(row(name="SZLHOLDINGS/synthetic-private",vis="private"))
   with f.open("w",encoding="utf-8",newline="") as out:
    w=csv.DictWriter(out,fieldnames=fields);w.writeheader();w.writerow(r)
   capture=io.StringIO()
   with patch.object(m.os,"unlink",side_effect=OSError(errno.EIO,"redacted synthetic failure")),contextlib.redirect_stdout(capture):
    self.assertEqual(m.main([str(f),"--owner-private-out",str(p)]),2)
   result=json.loads(capture.getvalue())
   self.assertEqual(result["state"],"HOLD");self.assertFalse(result["release_authority"])
   self.assertEqual(result["private_output_state"],"COMMITTED_CLEANUP_REQUIRED")
   self.assertEqual(result["private_output_retry"],"DO_NOT_RETRY_OR_OVERWRITE")
   self.assertNotIn("synthetic-private",capture.getvalue());self.assertNotIn(str(p),capture.getvalue())
   remnants=list(parent.glob(".workorders-*"));self.assertEqual(len(remnants),1)
   self.assertEqual(p.stat().st_ino,remnants[0].stat().st_ino)
   self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o600);self.assertEqual(stat.S_IMODE(remnants[0].stat().st_mode),0o600)
   self.assertEqual(p.read_bytes(),remnants[0].read_bytes())
   with self.assertRaises(FileExistsError):m.write_owner_private(p,m.plan([row()]))
 def test_post_commit_directory_sync_failure_is_not_refusal(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   parent=pathlib.Path(d);p=parent/"report.csv";real_sync=os.fsync
   def fail_directory(fd):
    if stat.S_ISDIR(os.fstat(fd).st_mode):raise OSError(errno.EIO,"synthetic durability failure")
    real_sync(fd)
   with patch.object(m.os,"fsync",side_effect=fail_directory):
    self.assertEqual(m.write_owner_private(p,m.plan([row()])),"COMMITTED_DURABILITY_UNVERIFIED")
   self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o600);self.assertEqual(list(parent.glob(".workorders-*")),[])
 def test_post_commit_cleanup_and_durability_failure(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   p=pathlib.Path(d)/"report.csv";real_sync=os.fsync
   def fail_directory(fd):
    if stat.S_ISDIR(os.fstat(fd).st_mode):raise OSError(errno.EIO,"synthetic durability failure")
    real_sync(fd)
   with patch.object(m.os,"fsync",side_effect=fail_directory),patch.object(m.os,"unlink",side_effect=OSError(errno.EIO,"cleanup failure")):
    self.assertEqual(m.write_owner_private(p,m.plan([row()])),"COMMITTED_CLEANUP_AND_DURABILITY_REQUIRED")
   self.assertTrue(p.exists())
 def test_link_error_with_verified_commit_is_not_retried(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   p=pathlib.Path(d)/"report.csv";real_link=os.link
   def link_then_error(*args,**kw):
    real_link(*args,**kw);raise OSError(errno.EIO,"synthetic ambiguous result")
   with patch.object(m.os,"link",side_effect=link_then_error) as call:
    self.assertEqual(m.write_owner_private(p,m.plan([row()])),"COMMITTED")
    self.assertEqual(call.call_count,1)
   self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o600)
 def test_unknown_publication_preserves_safe_temp_without_retry(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   parent=pathlib.Path(d);p=parent/"report.csv";real_stat=os.stat
   after_link=[False]
   def unknown_link(*args,**kw):
    after_link[0]=True;raise OSError(errno.EIO,"synthetic ambiguous link")
   def unknown_stat(path,*args,**kw):
    if after_link[0] and path=="report.csv":raise OSError(errno.EIO,"synthetic ambiguous read")
    return real_stat(path,*args,**kw)
   with patch.object(m.os,"link",side_effect=unknown_link) as call,patch.object(m.os,"stat",side_effect=unknown_stat):
    self.assertEqual(m.write_owner_private(p,m.plan([row()])),"PUBLICATION_UNKNOWN_CLEANUP_REQUIRED")
    self.assertEqual(call.call_count,1)
   self.assertFalse(p.exists());remnants=list(parent.glob(".workorders-*"));self.assertEqual(len(remnants),1)
   self.assertEqual(stat.S_IMODE(remnants[0].stat().st_mode),0o600)
 def test_precommit_failure_and_cleanup_error_is_separate(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   parent=pathlib.Path(d);p=parent/"report.csv"
   with patch.object(m.os,"fsync",side_effect=OSError(errno.EIO,"write failure")),patch.object(m.os,"unlink",side_effect=OSError(errno.EIO,"cleanup failure")):
    self.assertEqual(m.write_owner_private(p,m.plan([row()])),"REFUSED_CLEANUP_REQUIRED")
   self.assertFalse(p.exists());remnants=list(parent.glob(".workorders-*"));self.assertEqual(len(remnants),1)
   self.assertEqual(stat.S_IMODE(remnants[0].stat().st_mode),0o600)
 def test_no_existing_file_replacement(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   p=pathlib.Path(d)/"out.csv";p.write_text("preserve")
   f=pathlib.Path(d)/"in.csv";f.write_text("invalid")
   self.assertEqual(m.main([str(f),"--owner-private-out",str(p)]),2);self.assertEqual(p.read_text(),"preserve")
if __name__=="__main__":unittest.main()
