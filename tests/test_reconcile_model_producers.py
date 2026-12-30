"""Synthetic owner inputs. No live assets or private source identifiers."""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools import reconcile_model_producers as tool

NOW = datetime(2030, 1, 3, tzinfo=timezone.utc)
ACTIONS = ["VERIFY_EXACT_ARTIFACT_BYTES_AND_FORMAT", "RECOVER_EXECUTED_BASE_REVISION",
           "RECOVER_EXECUTED_CORPUS_REVISION", "VERIFY_RIGHTS", "DEFINE_INDEPENDENT_EVALUATION",
           "QUALIFY_EXISTING_RECEIPT_FILE", "VERIFY_RUNTIME_AND_RESOURCE_LEASE"]


def fixtures(n=2, hidden=1):
    orders = {"owner_only": True, "schema": "szl-dojo-model-qualification-workorders/v1",
              "model_count": n, "counts": dict.fromkeys(ACTIONS, n), "workorders": []}
    audits = [{"planned": r, "rows": [], "source_repo_declared_count": 0, "producer_proof_count": 0}
              for r in (hidden, n-hidden)]
    audits[0]["owner_only"] = True
    audits[1]["private_source_hint_count"] = 0
    for i in range(n):
        rid = f"SZLHOLDINGS/demo-{i}"
        orders["workorders"].append(dict(id=rid, revision="a"*40, training_authorized=False,
            live_metadata_verified=True, production_ready=False, required_actions=list(ACTIONS)))
        row = dict(model_id=rid, revision="a"*40, state="METADATA_VERIFIED",
                   source_repo_declarations=[], source_revision_fields=[], producer_binding_verified=False)
        if i < hidden:
            row["scope"] = "OWNER_ONLY"
        audits[int(i >= hidden)]["rows"].append(row)
    return orders, *audits


def pair():
    common = dict(model_id="SZLHOLDINGS/demo-1", revision="a"*40, role="evaluation",
        visibility="public", source_visibility="public", repository="szl-holdings/fixture",
        repository_id=101, executed_commit="b"*40, artifact_form="adapter",
        artifact_path="adapter_model.safetensors", artifact_sha256="c"*64,
        receipt_sha256="d"*64, receipt_git_blob="e"*40, executed_base_revision="f"*40,
        corpus_sha256="1"*64, scorer_sha256="2"*64)
    return {
        "declarations": {"schema": "szl.producer-declarations/v1", "owner_only": True,
                         "rows": [dict(common, disposition="HOLD")]},
        "observations": {"schema": "szl.producer-observations/v1", "owner_only": True,
                         "rows": [dict(common, observed_at="2030-01-02T23:59:59Z", integrity="HASH_VERIFIED",
                                       signer="EMBEDDED_KEY_VALID", rights="HOLD", independent_review="HOLD")]},
    }


class Reconciliation(unittest.TestCase):
    def test_305_revisions_and_2135_actions(self):
        report = tool.reconcile(*fixtures(305, 182))
        self.assertEqual((report["private_models"], report["public_models"]), (182, 123))
        self.assertEqual(report["required_actions"], 2135)
        self.assertEqual(report["evaluation_state"], "ABSENT")
        self.assertEqual(report["producer_verified_total"], 0)
        self.assertFalse(report["training_authorized"])
        self.assertNotIn("demo-", json.dumps(report))

    def test_same_id_in_both_scopes_is_rejected(self):
        o, private, public = fixtures()
        public["rows"][0]["model_id"] = private["rows"][0]["model_id"]
        with self.assertRaisesRegex(tool.AuditHold, "DUPLICATE"):
            tool.reconcile(o, private, public)

    def test_partial_reordered_or_drifted_audits(self):
        o, private, public = fixtures(7, 4)
        private["rows"].reverse()
        self.assertEqual(tool.reconcile(o, private, public)["models"], 7)
        for field, value in (("revision", "b"*40), ("producer_binding_verified", True),
                             ("revision", "0"*40), ("scope", "public")):
            bad = deepcopy(private)
            bad["rows"][0][field] = value
            with self.subTest(field=field), self.assertRaises(tool.AuditHold):
                tool.reconcile(o, bad, public)
        public["rows"].pop()
        with self.assertRaises(tool.AuditHold):
            tool.reconcile(o, private, public)

    def test_public_source_hint_cannot_borrow_private_visibility(self):
        o, private, public = fixtures()
        public["source_repo_declared_count"] = 1
        public["rows"][0]["source_repo_declarations"].append({"source_visibility": "private"})
        with self.assertRaisesRegex(tool.AuditHold, "SOURCE_VISIBILITY"):
            tool.reconcile(o, private, public)

    def test_matching_eval_never_counts_as_training_or_trust(self):
        report = tool.reconcile(*fixtures(), now=NOW, **pair())
        self.assertEqual(report["matching_records_by_role"], {"evaluation": 1})
        self.assertEqual(report["unresolved_observations"]["signer"], 1)
        self.assertEqual(report["production_state"], "HOLD")
        self.assertFalse(report["publication_authorized"])
        self.assertEqual(report["producer_verified_total"], 0)
        self.assertNotIn("fixture", json.dumps(report))

    def test_conflicting_digests_execute_pins_variants_and_roles(self):
        for field, value in (
            ("executed_commit", None), ("executed_commit", "main"), ("executed_commit", "1"*40),
            ("repository_id", True), ("artifact_sha256", "0"*64), ("artifact_sha256", "3"*64),
            ("receipt_git_blob", "6"*40), ("receipt_git_blob", "d"*64), ("receipt_sha256", "9"*64),
            ("artifact_form", "merged"), ("role", "training"), ("role", "publication"),
            ("executed_base_revision", None), ("executed_base_revision", "9"*40),
            ("corpus_sha256", None), ("scorer_sha256", None), ("source_visibility", "private"),
            ("artifact_path", "../file"), ("artifact_path", "merged.safetensors"),
            ("disposition", "RELEASED"), ("declared_base", "a"*40),
        ):
            data = pair()
            data["declarations"]["rows"][0][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(tool.AuditHold):
                tool.reconcile(*fixtures(), now=NOW, **data)

    def test_observation_window_and_integrity(self):
        for key, val in (("observed_at", "2030-01-02T00:00:00Z"), ("observed_at", "2030-01-03T00:00:01Z"),
                         ("integrity", "DECLARED"), ("signer", "TRUSTED_BY_MODEL")):
            data = pair()
            data["observations"]["rows"][0][key] = val
            with self.subTest(key=key), self.assertRaises(tool.AuditHold):
                tool.reconcile(*fixtures(), now=NOW, **data)

    def test_duplicate_missing_and_role_mismatched_proofs(self):
        data = pair()
        with self.assertRaises(tool.AuditHold):
            tool.reconcile(*fixtures(), now=NOW, declarations=data["declarations"])
        data["observations"]["rows"] *= 2
        with self.assertRaisesRegex(tool.AuditHold, "AMBIGUOUS"):
            tool.reconcile(*fixtures(), now=NOW, **data)

    def test_aggregate_cli_binds_file_bytes(self):
        with tempfile.TemporaryDirectory() as root:
            args = []
            for key, doc in zip(("orders", "private", "public"), fixtures()):
                path = Path(root) / key
                raw = json.dumps(doc, indent=2).replace("\n", "\r\n").encode()
                path.write_bytes(raw)
                args.extend(["--"+key, str(path), hashlib.sha256(raw).hexdigest()])
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(tool.main(args), 0)
                args[-1] = "0"*64
                self.assertEqual(tool.main(args), 2)
            self.assertNotIn("demo-", buf.getvalue())
            self.assertNotIn(root, buf.getvalue())
            self.assertEqual(json.loads(buf.getvalue().splitlines()[-1])["status"], "HOLD")
