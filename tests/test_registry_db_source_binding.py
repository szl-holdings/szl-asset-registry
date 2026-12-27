"""Synthetic metadata-only tests of exact source-binding admission and load."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from registry_db import loader, source_binding
from registry_db_fixtures import write_raw, H2
import ingest_snapshot_helper as helper

TARGET = "SZLHOLDINGS/core-space"
ASSET = "hf_space:" + TARGET
DIGEST = "a" * 64


def card():
    return {"schema": source_binding.CARD,
            "source": {"repository": "szl-holdings/core", "revision": H2,
                       "assets": {"app.py": {"sha256": DIGEST}}},
            "target": {"repo_id": TARGET, "repo_type": "space"}}


def publication():
    doc = card()
    doc["schema"] = source_binding.PUBLICATION
    doc["managedFiles"] = doc["source"].pop("assets")
    doc.pop("target")
    doc["destination"] = {"repoId": TARGET, "repoType": "space"}
    return doc


class ParserTests(unittest.TestCase):
    def parse(self, doc):
        return source_binding.parse(doc, expected_kind="space", expected_repo_id=TARGET)

    def test_both_recognized_schemas_only_with_context(self):
        for doc in (card(), publication()):
            with self.subTest(schema=doc["schema"]):
                self.assertEqual(self.parse(doc)["grade"], "verified_pin")
                self.assertEqual(source_binding.parse(doc)["grade"], "declared")

    def test_unverified_claims_are_declared(self):
        cases = [
            ("unknown_schema", lambda d: d.update(schema="unknown/v1")),
            ("invalid_schema_type", lambda d: d.update(schema=[])),
            ("zero_revision", lambda d: d["source"].update(revision="0"*40)),
            ("non_hex_revision", lambda d: d["source"].update(revision="G"*40)),
            ("short_revision", lambda d: d["source"].update(revision="abcdef")),
            ("missing_revision", lambda d: d["source"].pop("revision")),
            ("wrong_revision_type", lambda d: d["source"].update(revision=1)),
            ("zero_digest", lambda d: d["source"]["assets"]["app.py"].update(sha256="0"*64)),
            ("non_hex_digest", lambda d: d["source"]["assets"]["app.py"].update(sha256="x"*64)),
            ("missing_digest", lambda d: d["source"]["assets"]["app.py"].pop("sha256")),
            ("empty_digests", lambda d: d["source"].update(assets={})),
            ("missing_target", lambda d: d.pop("target")),
            ("malformed_target", lambda d: d.update(target=1)),
            ("wrong_target_type", lambda d: d["target"].update(repo_type="model")),
            ("wrong_target_name", lambda d: d["target"].update(repo_id="SZLHOLDINGS/other")),
            ("foreign_target", lambda d: d["target"].update(repo_id="foreign/core-space")),
            ("missing_target_type", lambda d: d["target"].pop("repo_type")),
            ("conflicting_target_alias", lambda d: d["target"].update(repoId="foreign/core-space")),
            ("conflicting_file_map", lambda d: d.update(managedFiles={"app.py": {"sha256": DIGEST}})),
            ("conflicting_target_object", lambda d: d.update(destination={"repoId": TARGET, "repoType": "space"})),
        ]
        for label, mutate in cases:
            with self.subTest(label=label):
                doc = card()
                mutate(doc)
                self.assertEqual(self.parse(doc)["grade"], "declared")

    def test_foreign_malformed_sources_are_not_remapped(self):
        for repo in ("foreign/core", "core", "szl-holdings/nested/core",
                     "https://github.com/szl-holdings/core", "szl-holdings/..", 1):
            with self.subTest(repo=repo):
                doc = card()
                doc["source"]["repository"] = repo
                self.assertIsNone(self.parse(doc))
                self.assertIsNone(source_binding.github_asset_id(repo))

    def test_publication_wrong_type_and_alias_conflicts_are_declared(self):
        for update in ({"repoType": "dataset"}, {"repoId": "SZLHOLDINGS/other"}, {"repo_id": TARGET}):
            with self.subTest(update=update):
                doc = publication()
                doc["destination"].update(update)
                self.assertEqual(self.parse(doc)["grade"], "declared")


class IngestTests(unittest.TestCase):
    def check(self, doc, expected_state, expected_grade, *, key="space:" + TARGET,
              snapshot_mutator=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root/"raw"
            write_raw(raw, hf_pin=H2, repo_head=H2)
            # Remove the independent sync-commit pin so the new source-binding
            # path is adjudicated in isolation.
            (raw/"hf/hf_commits.json").write_text('{"items": {}}')
            (raw/"hf/hf_source_bindings.json").write_text(json.dumps(
                {"items": {key: {"doc": doc}}}))
            snap = helper.build(str(raw), tmp)
            if snapshot_mutator:
                snap["meta"].pop("snapshot_sha256", None)
                snapshot_mutator(snap)
            db = str(root/"test.sqlite")
            loader.load(db, snap)
            with closing(sqlite3.connect(db)) as c:
                self.assertEqual(c.execute(
                    "SELECT alignment_state FROM asset_alignment WHERE asset_id=?",
                    (ASSET,)).fetchone()[0], expected_state)
                rows = c.execute(
                    "SELECT upstream_asset_id, binding_grade FROM source_bindings "
                    "WHERE asset_id=? AND binding_kind='source_binding_json'", (ASSET,)
                ).fetchall()
                self.assertEqual(rows, [] if expected_grade is None else
                                 [("github_repo:szl-holdings/core", expected_grade)])

    def test_valid_card_and_publication_ingest(self):
        for doc in (card(), publication()):
            with self.subTest(schema=doc["schema"]):
                self.check(doc, "ALIGNED", "verified_pin")

    def test_schema_and_same_slug_type_mismatch_do_not_align(self):
        for mutation in (
            lambda d: d.update(schema="unknown"),
            lambda d: d["target"].update(repo_type="dataset"),
            lambda d: d["target"].update(repo_id="SZLHOLDINGS/other"),
            lambda d: d["target"].pop("repo_type"),
            lambda d: d["source"].update(revision="0"*40),
            lambda d: d["source"]["assets"]["app.py"].update(sha256="e"*63+"!"),
        ):
            doc = card()
            mutation(doc)
            self.check(doc, "UNKNOWN", "declared")

    def test_foreign_source_is_unknown_without_binding(self):
        doc = card()
        doc["source"]["repository"] = "foreign/core"
        self.check(doc, "UNKNOWN", None)

    def test_untyped_unknown_and_foreign_observation_keys_never_alias_space(self):
        for key in (TARGET, "space:foreign/core-space", "unknown:"+TARGET):
            self.check(card(), "UNTRACEABLE", None, key=key)

    def test_legacy_snapshot_without_typed_pin_evidence_is_downgraded(self):
        def remove_metadata(snap):
            row = next(b for b in snap["bindings"] if b["kind"] == "source_binding_json")
            row.pop("pin_schema")
            row.pop("pin_target_type")
        self.check(card(), "UNKNOWN", "declared", snapshot_mutator=remove_metadata)

    def test_loader_rechecks_mismatch_and_never_remaps_foreign_source(self):
        def wrong_type(snap):
            next(b for b in snap["bindings"] if b["kind"] == "source_binding_json")["pin_target_type"] = "model"
        def wrong_repo(snap):
            next(b for b in snap["bindings"] if b["kind"] == "source_binding_json")["pin_repository"] = "other/core"
        self.check(card(), "UNKNOWN", "declared", snapshot_mutator=wrong_type)
        self.check(card(), "UNKNOWN", None, snapshot_mutator=wrong_repo)


if __name__ == "__main__":
    unittest.main()
