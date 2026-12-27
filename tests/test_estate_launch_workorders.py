import copy,importlib.util,pathlib,tempfile,unittest
p=pathlib.Path(__file__).resolve().parents[1]/"tools/build_estate_launch_workorders.py"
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
 def test_no_existing_file_replacement(self):
  with tempfile.TemporaryDirectory() as d:
   p=pathlib.Path(d)/"out.csv";p.write_text("preserve")
   f=pathlib.Path(d)/"in.csv";f.write_text("invalid")
   self.assertEqual(m.main([str(f),"--owner-private-out",str(p)]),2);self.assertEqual(p.read_text(),"preserve")
if __name__=="__main__":unittest.main()
