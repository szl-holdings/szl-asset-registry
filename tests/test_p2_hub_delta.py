"""Offline comparisons only. No provider access, clock delays or customer data."""
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from tools import p2_hub_delta as delta
from tools import observe_anonymous_hub as hub


NAME = "SZLHOLDINGS/fixture-never-echo"
PIN = "1" * 40


def fixture():
    return SimpleNamespace(
        rows=[dict(kind=kind, name=NAME, revision=PIN) for kind in delta.KINDS],
        digest="b" * 64,
    )


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.catalog = fixture()
        self.calls = Counter()
        self.modify = lambda *args: None
        self.wait = Mock()

    def get(self, url, timeout):
        hub.validate_get_url(url)
        self.assertLessEqual(timeout, 15)
        parts = urlsplit(url).path.split("/")
        kind, detail = parts[2], len(parts) > 3
        self.calls[kind, detail] += 1
        row = {"id": NAME, "sha": PIN, "private": False}
        if kind != "spaces" or detail:
            row["gated"] = False
        self.modify(kind, detail, self.calls[kind, detail], row)
        return json.dumps(row if detail else [row]).encode(), []

    def run_check(self, mode="--listings", **kwargs):
        report = delta.observe(mode, catalog_factory=lambda: self.catalog,
                               get=self.get, wait=self.wait, **kwargs)
        self.assertEqual(report["status"], "HOLD")
        for flag in ("publication_authority", "mutation_allowed"):
            self.assertIs(report[flag], False)
        self.assertNotIn(NAME, json.dumps(report))
        self.assertNotIn(PIN, json.dumps(report))
        return report

    def test_counts_and_gating(self):
        self.catalog.rows.extend([
            dict(kind="hf_model", name=NAME + "-old", revision=PIN),
            dict(kind="github_repo"), dict(kind="hf_bucket")])
        self.catalog.rows[0]["revision"] = "2" * 40
        self.catalog.rows[1]["revision"] = "UNKNOWN"
        self.catalog.rows[3]["name"] += "-old"
        out = self.run_check()
        self.assertEqual(out["excluded"], {"github_repo": 1, "hf_bucket": 1})
        rows = out["by_kind"]
        self.assertEqual(rows["models"]["revision_differs"], 1)
        self.assertEqual(rows["datasets"]["catalog_revision_unknown"], 1)
        self.assertEqual(rows["kernels"]["listing_only"], 1)
        self.assertEqual(rows["spaces"]["equal_by_gate"]["unknown"], 1)
        self.assertEqual(out["pinned_readback_passes"], 0)
        self.wait.assert_not_called()
        self.assertEqual(sum(self.calls.values()), 8)
        for r in rows.values():
            common = r["revision_equal"] + r["revision_differs"] + r["catalog_revision_unknown"]
            self.assertEqual(common + r["catalog_only_unconfirmed"], r["catalog"])
            self.assertEqual(common + r["listing_only"], r["listed"])
            self.assertEqual(sum(r["equal_by_gate"].values()), r["revision_equal"])

    def test_double_pinned_readback_preserves_gating(self):
        def gated(kind, detail, count, row):
            if kind == "models":
                row["gated"] = "manual"
        self.modify = gated
        out = self.run_check("--confirm-revisions")
        self.assertEqual(out["pinned_readback_passes"], 2)
        self.assertEqual(out["by_kind"]["models"]["equal_by_gate"]["gated"], 1)
        self.assertEqual(out["by_kind"]["spaces"]["equal_by_gate"]["ungated"], 1)
        self.assertEqual(sum(self.calls.values()), 16)
        self.wait.assert_called_once_with(301)

    def test_provider_changed(self):
        def change(kind, detail, count, row):
            if count == 2:
                row["sha"] = "2" * 40
        self.modify = change
        out = self.run_check()
        self.assertEqual(out["phase"], "LISTING_AGREEMENT")
        self.assertNotIn("by_kind", out)

    def test_disagreement_only_on_second_detail(self):
        def change(kind, detail, count, row):
            if kind == "spaces" and detail and count == 2:
                row["gated"] = True
        self.modify = change
        report = self.run_check("--confirm-revisions")
        self.assertEqual(report["phase"], "GATE_AGREEMENT")
        self.assertNotIn("by_kind", report)

    def test_missing_visibility_or_revision(self):
        for field in ("private", "sha"):
            self.modify = lambda *args: args[-1].pop(field)
            self.assertEqual(self.run_check()["result"], "INDETERMINATE")

    def test_readback_id_mismatch(self):
        def change(kind, detail, count, row):
            if detail:
                row["id"] = NAME + "-wrong"
        self.modify = change
        self.assertEqual(self.run_check("--confirm-revisions")["phase"], "FIRST_READBACK")
        self.wait.assert_not_called()

    def test_duplicate_catalog_row(self):
        self.catalog.rows.append(self.catalog.rows[0])
        self.assertEqual(self.run_check()["result"], "INDETERMINATE")

    def test_rate_limit_fails_closed(self):
        self.get = Mock(side_effect=hub.ObservationError("RATE_LIMITED"))
        result = self.run_check()
        self.assertEqual(result["reason"], "RATE_LIMITED")
        self.assertNotIn("by_kind", result)
        self.get.assert_called_once()

    def test_invalid_time(self):
        t = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for offset in (-1, hub.MAX_WINDOW + 1):
            now = Mock(side_effect=[t, t + timedelta(seconds=offset)])
            self.assertEqual(self.run_check(now=now)["phase"], "WINDOW")

    def test_failed_or_duplicate_page(self):
        for response in (OSError(NAME), (b'[{"id":"a","id":"b"}]', [])):
            self.get = Mock(side_effect=[response])
            self.assertEqual(self.run_check()["result"], "INDETERMINATE")

    def test_bad_arguments_do_not_echo_or_contact_hub(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(delta.main([NAME]), 2)
            self.assertEqual(delta.main([]), 2)
            self.assertEqual(delta.main(["--help"]), 0)
        self.assertNotIn(NAME, output.getvalue())

    def test_difference_exit_code_is_not_publication_approval(self):
        report = self.run_check()
        with patch.object(delta, "observe", return_value=report), redirect_stdout(StringIO()):
            self.assertEqual(delta.main(["--listings"]), 0)
            report["by_kind"]["models"]["revision_equal"] = 0
            self.assertEqual(delta.main(["--listings"]), 1)
