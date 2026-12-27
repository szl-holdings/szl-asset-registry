import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.reconcile_public_observation import reconcile, ReconcileError, main
from tools.validate import validate_map, ValidationError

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
    def assert_hold_only(self, report):
        self.assertEqual(report["schema"],"szl.public-reconciliation-hold-report/v2")
        self.assertEqual(report["release_admission"],"HOLD")
        self.assertEqual(report["status"],"HOLD")
        self.assertEqual(report["observation_origin"],"SUPPLIED_OBSERVATION_UNVERIFIED")
        self.assertEqual(report["visibility_now"],"NOT_ATTESTED")
        self.assertEqual(report["producer_identity"],"NOT_ATTESTED")
        self.assertEqual(report["identifier_output"],"DISABLED")
        self.assertNotIn("assets",report)
        self.assertNotIn("SZLHOLDINGS/",json.dumps(report))
        self.assertNotIn("synthetic-",json.dumps(report))
        self.assertTrue(all(type(v) is int and v>=0 for v in report["counts"].values()))

    def test_aggregate_only_and_typed_twins(self):
        s=reconcile(snapshot(),old([row("synthetic-hidden",private=True),
                                    row("synthetic-unconfirmed")]),NOW)
        self.assert_hold_only(s)
        self.assertEqual(s["counts"]["asserted_observed_typed_rows"],3)
        self.assertEqual(s["counts"]["withheld_old_private_rows"],1)
        self.assertEqual(s["counts"]["withheld_unconfirmed_public_rows"],1)

    def test_previously_private_and_guessed_observations_stay_hold(self):
        rows=[row("synthetic-known-private",private=True,method="card",source="synthetic-source")]
        observed=snapshot()
        observed["rows"][0]["id"]="SZLHOLDINGS/synthetic-known-private"
        observed["rows"][1]["id"]="SZLHOLDINGS/synthetic-guessed-private"
        s=reconcile(observed,old(rows),NOW,github())
        self.assert_hold_only(s)
        self.assertEqual(s["counts"]["new_or_previously_private"],3)

    def test_count_asserted_legacy_hint_match_without_exposing_name(self):
        rows=[row("synthetic-visible",method="card",source="synthetic-source")]
        s=reconcile(snapshot(),old(rows),NOW,github())
        self.assert_hold_only(s)
        self.assertEqual(s["counts"]["asserted_source_hint_matches_not_provenance"],1)
        s=reconcile(snapshot(),old(rows),NOW)
        self.assert_hold_only(s)
        self.assertEqual(s["counts"]["hints_withheld_unconfirmed_source"],1)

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
            lambda s:s["rows"][0].update(source_repo="synthetic-private-nested"),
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

    def test_cli_no_overwrite_and_report_stdout_are_identical(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            (p/"obs").write_text(json.dumps(snapshot()))
            (p/"map").write_text(json.dumps(old([row("synthetic-withheld",private=True)])))
            out=p/"report"
            args=["--public-observation",str(p/"obs"),"--existing-map",str(p/"map"),
                  "--as-of",NOW,"--report-out",str(out)]
            buf=io.StringIO()
            with contextlib.redirect_stdout(buf): self.assertEqual(main(args),0)
            data=out.read_bytes()
            self.assertEqual(data,buf.getvalue().encode())
            self.assert_hold_only(json.loads(data))
            with contextlib.redirect_stdout(buf):self.assertEqual(main(args),1)
            self.assertEqual(data,out.read_bytes())

    def test_cli_duplicate_json_blocks_before_output(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/"obs").write_text('{"schema":"bad","schema":"synthetic-private-id"}')
            (p/"map").write_text(json.dumps(old([])))
            buf=io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(main(["--public-observation",str(p/"obs"),"--existing-map",str(p/"map"),
                "--as-of",NOW,"--report-out",str(p/"out")]),1)
            self.assertFalse((p/"out").exists())
            self.assertNotIn("synthetic-private-id",buf.getvalue())

    def test_exact_main_validator_rejects_hold_envelope(self):
        report=reconcile(snapshot(),old([]),NOW)
        with self.assertRaises(ValidationError):
            validate_map(report)

    def test_malformed_cli_and_removed_candidate_option_never_echo_identifiers(self):
        for argv in (
            ["--synthetic-private-id"],
            ["--public-observation","synthetic-private-id","--existing-map"],
            ["--public-observation","synthetic-private-id","--existing-map","x","--as-of",NOW,
             "--candidate-out","synthetic-private-id"],
            ["--public-observ","synthetic-private-id"],
        ):
            out,err=io.StringIO(),io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(main(argv),1)
            self.assertEqual(json.loads(out.getvalue())["status"],"HOLD")
            self.assertEqual(err.getvalue(),"")
            self.assertNotIn("synthetic-private-id",out.getvalue())
