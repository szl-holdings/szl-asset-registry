import copy,csv,errno,importlib.util,os,pathlib,stat,tempfile,unittest
from unittest.mock import patch
p=pathlib.Path(__file__).resolve().parents[1]/"tools/build_estate_launch_workorders.py"
ROOT=p.parents[1]
s=importlib.util.spec_from_file_location("workorders",p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
def row(kind="hf_model",name="SZLHOLDINGS/test",revision="a"*40,vis="public",archived="False"):
 return {"kind":kind,"identity":name,"revision":revision,"visibility":vis,"archived":archived}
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
   try:m.write_owner_private(p,m.plan([row(name="SZLHOLDINGS/synthetic-private",vis="private")]))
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
 def test_no_existing_file_replacement(self):
  with tempfile.TemporaryDirectory(dir=ROOT) as d:
   p=pathlib.Path(d)/"out.csv";p.write_text("preserve")
   f=pathlib.Path(d)/"in.csv";f.write_text("invalid")
   self.assertEqual(m.main([str(f),"--owner-private-out",str(p)]),2);self.assertEqual(p.read_text(),"preserve")
if __name__=="__main__":unittest.main()
