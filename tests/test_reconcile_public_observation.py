import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from tools.reconcile_public_observation import reconcile, ReconcileError, main

NOW="2026-01-01T00:30:00Z"
STAMP="2026-01-01T00:00:00Z"

def row(name,kind="models",private=False,method="unmapped",source=None,family="other"):
    return dict(id="SZLHOLDINGS/"+name,type=kind,private=private,
                method=method,source_repo=source,family=family)

def old(rows):
    from collections import Counter
    stats={m:sum(r["method"]==m for r in rows) for m in ("name","card","override","unmapped")}
    return dict(generated=STAMP,assets=rows,stats=stats,
                coverage=dict(total=len(rows),mapped=len(rows)-stats["unmapped"],unmapped=stats["unmapped"]),
                unmapped_family_counts=dict(Counter(r["family"] for r in rows if r["method"]=="unmapped")))

def snapshot():
    rows=[row("synthetic-visible"),row("synthetic-fresh","datasets"),row("synthetic-fresh","spaces")]
    return dict(schema="szl.public-hub-observation/v1",observed_at=STAMP,
                source="anonymous_public_typed_list", complete_types=["models","datasets","spaces"],
                rows=[{k:r[k] for k in ("id","type","private")} for r in rows])

def github():
    return dict(schema="szl.public-github-observation/v1",observed_at=STAMP,
                source="anonymous_public_org_repos", rows=[dict(name="synthetic-source",private=False)])

class TestReconcile(unittest.TestCase):
    def test_public_only_and_typed_twins(self):
        c,s=reconcile(snapshot(),old([row("synthetic-hidden",private=True),
                                     row("synthetic-unconfirmed")]),NOW)
        self.assertEqual(len(c["assets"]),3)
        self.assertEqual(len({(x["type"],x["id"]) for x in c["assets"]}),3)
        self.assertTrue(all(x["private"] is False for x in c["assets"]))
        self.assertNotIn("synthetic-hidden",json.dumps((c,s)))
        self.assertNotIn("synthetic-unconfirmed",json.dumps((c,s)))
        self.assertEqual(s["counts"]["withheld_old_private_rows"],1)
        self.assertEqual(s["counts"]["withheld_unconfirmed_public_rows"],1)
        self.assertEqual(s["release_admission"],"HOLD")
    def test_previously_private_is_unmapped_even_if_now_observed(self):
        rows=[row("synthetic-visible",private=True,method="card",source="synthetic-source")]
        c,s=reconcile(snapshot(),old(rows),NOW,github())
        self.assertTrue(all(x["source_repo"] is None for x in c["assets"]))
        self.assertEqual(s["counts"]["new_or_previously_private"],3)
    def test_preserve_only_explicitly_public_legacy_source_hint(self):
        rows=[row("synthetic-visible",method="card",source="synthetic-source")]
        c,s=reconcile(snapshot(),old(rows),NOW,github())
        self.assertEqual(c["assets"][0]["source_repo"],"synthetic-source")
        self.assertEqual(s["producer_identity"],"NOT_ATTESTED")
        self.assertEqual(s["counts"]["legacy_hints_retained_not_provenance"],1)
        c,s=reconcile(snapshot(),old(rows),NOW)
        self.assertEqual(c["assets"][0]["method"],"unmapped")
        self.assertNotIn("synthetic-source",json.dumps(c))
    def test_reject_private_missing_unknown_duplicate(self):
        for change in (
            lambda s:s["rows"][0].update(private=True),
            lambda s:s["rows"][0].pop("private"),
            lambda s:s["rows"][0].update(type="unknown"),
            lambda s:s["rows"].append(copy.copy(s["rows"][0])),
            lambda s:s["rows"][0].update(id="SZLHOLDINGS/../bad"),
            lambda s:s["rows"][0].update(private=0),
            lambda s:s["complete_types"].pop(),
            lambda s:s.update(observed_at="2025-01-01T00:00:00Z"),
            lambda s:s.update(observed_at="2026-01-01T00:31:00Z"),
        ):
            with self.subTest(change=change):
                s=snapshot();change(s)
                with self.assertRaises(ReconcileError): reconcile(s,old([]),NOW)
    def test_invalid_existing_counts_and_duplicate(self):
        d=old([row("synthetic-visible")]);d["coverage"]["total"]=77
        with self.assertRaises(ReconcileError):reconcile(snapshot(),d,NOW)
        with self.assertRaises(ReconcileError):reconcile(snapshot(),old([row("synthetic-visible")]*2),NOW)
    def test_invalid_source_observation(self):
        g=github();g["rows"][0]["private"]=True
        with self.assertRaises(ReconcileError):reconcile(snapshot(),old([]),NOW,g)
    def test_deterministic_input_order(self):
        s=snapshot();v=old([row("synthetic-visible")])
        a=reconcile(s,v,NOW)
        s["rows"].reverse()
        self.assertEqual(a,reconcile(s,v,NOW))
    def test_cli_no_overwrite_and_no_identifier_in_stdout(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            (p/"obs").write_text(json.dumps(snapshot()))
            (p/"map").write_text(json.dumps(old([row("synthetic-withheld",private=True)])))
            out=p/"candidate"
            args=["--public-observation",str(p/"obs"),"--existing-map",str(p/"map"),
                  "--as-of",NOW,"--candidate-out",str(out)]
            buf=io.StringIO()
            with contextlib.redirect_stdout(buf): self.assertEqual(main(args),0)
            self.assertNotIn("SZLHOLDINGS/",buf.getvalue())
            data=out.read_bytes()
            self.assertNotIn(b"synthetic-withheld",data)
            with contextlib.redirect_stdout(buf):self.assertEqual(main(args),1)
            self.assertEqual(data,out.read_bytes())
    def test_cli_duplicate_json_blocks_before_output(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/"obs").write_text('{"schema":"bad","schema":"private-id"}')
            (p/"map").write_text(json.dumps(old([])))
            buf=io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(main(["--public-observation",str(p/"obs"),"--existing-map",str(p/"map"),
                "--as-of",NOW,"--candidate-out",str(p/"out")]),1)
            self.assertFalse((p/"out").exists())
            self.assertNotIn("private-id",buf.getvalue())
