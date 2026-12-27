import copy, importlib.util, json, pathlib, tempfile, unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("mirror_audit",ROOT/"tools/audit_pypi_mirror_provenance.py")
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
def fixture():
 rows=[]
 for p in sorted(m.PROJECTS):
  repo="szl-holdings/source"
  rows.append({"project":p,"http":"200","version":"1.0","normalized_name_match":True,"requires_python":">=3.10","repository_claims":[repo],"file_count":1,"checked":1,"files":[{"filename":p.replace("-","_")+"-1.0-py3-none-any.whl","sha256":"a"*64,"type":"bdist_wheel","yanked":False,"provenance_http":"200","publishers":[{"kind":"GitHub","repository":repo,"workflow":"release.yml"}],"subject_match":True,"cryptographic_verification":False}]})
 return {"schema":"szl.pypi-mirror-observation/v1","observed_at":"2026-12-27T06:00:00+00:00","projects":rows}
class TestAudit(unittest.TestCase):
 def test_all_metadata_matches_never_authorizes(self):
  r=m.audit(fixture());self.assertEqual(r["candidate_count"],12);self.assertEqual(r["state"],"HOLD");self.assertFalse(r["ownership_verified"]);self.assertFalse(r["release_authority"]);self.assertFalse(r["archive_authority"])
 def test_external_source(self):
  d=fixture();d["projects"][0]["repository_claims"]=["third-party/project"];self.assertEqual(m.check_project(d["projects"][0])["state"],"EXTERNAL_SOURCE_CLAIM_HOLD")
 def test_wrong_publisher(self):
  d=fixture();d["projects"][0]["files"][0]["publishers"][0]["repository"]="szl-holdings/other";self.assertEqual(m.check_project(d["projects"][0])["state"],"REPOSITORY_PUBLISHER_MISMATCH_HOLD")
 def test_missing_publisher(self):
  d=fixture();d["projects"][0]["files"][0]["publishers"]=[];self.assertEqual(m.check_project(d["projects"][0])["state"],"INCOMPLETE_PROVENANCE_HOLD")
 def test_missing_repo(self):
  d=fixture();d["projects"][0]["repository_claims"]=[];self.assertEqual(m.check_project(d["projects"][0])["state"],"MISSING_REPOSITORY_CLAIM_HOLD")
 def test_subject_mismatch(self):
  d=fixture();d["projects"][0]["files"][0]["subject_match"]=False;self.assertEqual(m.check_project(d["projects"][0])["state"],"INCOMPLETE_PROVENANCE_HOLD")
 def test_forged_verification_flag(self):
  d=fixture();d["projects"][0]["files"][0]["cryptographic_verification"]=True;self.assertEqual(m.check_project(d["projects"][0])["state"],"UNSUPPORTED_VERIFICATION_CLAIM_HOLD")
 def test_truncated_inventory(self):
  d=fixture();d["projects"][0]["file_count"]=2;self.assertEqual(m.check_project(d["projects"][0])["state"],"FILE_INVENTORY_INCOMPLETE_HOLD")
 def test_yanked(self):
  d=fixture();d["projects"][0]["files"][0]["yanked"]=True;self.assertEqual(m.check_project(d["projects"][0])["state"],"YANKED_OR_UNKNOWN_HOLD")
 def test_unicode_lookalike(self):
  self.assertRaises(ValueError,m.norm,"szⅼ")
 def test_separator_normalization(self):self.assertEqual(m.norm("SZL_Receipt.DSSE"),"szl-receipt-dsse")
 def test_duplicate_normalized_project(self):
  d=fixture();d["projects"][-1]["project"]=d["projects"][0]["project"].upper();self.assertRaises(ValueError,m.audit,d)
 def test_duplicate_artifact(self):
  r=fixture()["projects"][0];r["files"].append(copy.deepcopy(r["files"][0]));r["checked"]=r["file_count"]=2;self.assertEqual(m.check_project(r)["state"],"ARTIFACT_IDENTITY_INVALID_HOLD")
 def test_404_not_absent_or_owned(self):
  r=fixture()["projects"][0];r["http"]="404";self.assertEqual(m.check_project(r)["state"],"METADATA_UNAVAILABLE_HOLD")
 def test_wrong_project_and_version_and_type(self):
  for filename,kind in [("other-1.0-py3-none-any.whl","bdist_wheel"),("szl-9.0-py3-none-any.whl","bdist_wheel"),("szl-1.0.tar.gz","bdist_wheel"),("szl-1.0-py3-none-any.whl","sdist"),("szl-1.0-py3-none-any.whl","unknown"),("szl-1.0.whl","bdist_wheel")]:
   with self.subTest(filename=filename,kind=kind):
    r=fixture()["projects"][0];r["files"][0]["filename"]=filename;r["files"][0]["type"]=kind
    self.assertEqual(m.check_project(r)["state"],"ARTIFACT_NAME_VERSION_TYPE_HOLD")
 def test_realistic_sdist_and_build_tag(self):
  r=fixture()["projects"][0];self.assertEqual(r["project"],"szl")
  for filename,kind in [("szl-1.0.tar.gz","sdist"),("szl-1.0.zip","sdist"),("szl-1.0-1-py3-none-any.whl","bdist_wheel")]:
   with self.subTest(filename=filename):
    r["files"][0]["filename"]=filename;r["files"][0]["type"]=kind
    self.assertEqual(m.check_project(r)["state"],"SOURCE_CANDIDATE_UNVERIFIED")
 def test_version_canonical_and_malformed(self):
  for v in ("invalid","1.a","v1.0"," 1.0","1.0 "):
   r=fixture()["projects"][0];r["version"]=v
   self.assertEqual(m.check_project(r)["state"],"METADATA_INVALID_HOLD")
 def test_normalized_version_and_project(self):
  r=next(x for x in fixture()["projects"] if x["project"]=="szl-receipt-dsse")
  r["project"]="SZL_RECEIPT.DSSE";r["version"]="1.0rc1"
  r["files"][0]["filename"]="szl_receipt_dsse-1.0rc1-py3-none-any.whl"
  self.assertEqual(m.check_project(r)["state"],"SOURCE_CANDIDATE_UNVERIFIED")
  r["files"][0]["filename"]="szl_receipt_dsse-1.0.0rc1-py3-none-any.whl"
  self.assertEqual(m.check_project(r)["state"],"ARTIFACT_NAME_VERSION_TYPE_HOLD")
 def test_missing_parser_holds(self):
  from unittest.mock import patch
  with patch.object(m,"Version",None):
   self.assertEqual(m.check_project(fixture()["projects"][0])["state"],"FILENAME_PARSER_UNAVAILABLE_HOLD")
 def test_duplicate_json(self):
  with tempfile.TemporaryDirectory() as d:
   p=pathlib.Path(d)/"a.json";p.write_text('{"x":1,"x":2}',encoding="utf-8");self.assertRaises(ValueError,m.read_observation,p)
if __name__=="__main__":unittest.main()
