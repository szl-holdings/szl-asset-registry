"""Synthetic projection checks. No network, owner data or Hub credential."""
import json
import unittest
from unittest.mock import MagicMock, patch

from tools.check_projection_visibility import (CATALOG, MAP, allowed_counts, catalog_index,
                                               public_keys, verify)

ID = "SZLHOLDINGS/example"


class ProjectionChecks(unittest.TestCase):
    def test_unchanged_projection_does_no_network_io(self):
        client = MagicMock()
        self.assertEqual(verify(["README.md"], client), {})
        client.open.assert_not_called()

    def test_exact_type_and_shared_name_are_distinct_rules(self):
        rows = {("models", ID): True, ("datasets", ID): False}
        expected = {"typed_public_unconfirmed": 0, "unconfirmed_shared_names": 0}
        self.assertEqual(allowed_counts(rows, {("datasets", ID)}), expected)
        self.assertEqual(allowed_counts(rows, {("spaces", ID)})["typed_public_unconfirmed"], 1)
        self.assertEqual(allowed_counts(rows, set()), {k: 1 for k in expected})
        self.assertNotIn(ID, json.dumps(allowed_counts(rows, set())))

    def test_catalog_typed_names_and_rejections(self):
        row = {"asset_kind": "hf_kernel", "name": ID, "asset_id": "hf_kernel:" + ID,
               "visibility": "public"}
        self.assertEqual(catalog_index([row]), {("kernels", ID): False})
        for change in ({"visibility": "private"}, {"asset_id": "hf_space:" + ID},
                       {"name": "../file", "asset_id": "hf_kernel:../file"}):
            with self.assertRaises(ValueError):
                catalog_index([{**row, **change}])
        with self.assertRaises(ValueError):
            catalog_index([row, row])

    @patch("tools.check_projection_visibility.public_keys", return_value=set())
    def test_unchanged_row_regression_blocks_a_changed_projection(self, _):
        content = {"assets": [{"private": False, "type": "models", "id": ID}]}
        with patch("pathlib.Path.read_bytes", return_value=json.dumps(content).encode()):
            report = verify([MAP], MagicMock())
        self.assertEqual(report["asset_map"]["typed_public_unconfirmed"], 1)
        self.assertNotIn(ID, json.dumps(report))

    @patch("tools.check_projection_visibility.public_keys", return_value=set())
    def test_bucket_needs_direct_confirmation(self, _):
        row = {"asset_kind": "hf_bucket", "asset_id": "hf_bucket:" + ID,
               "name": ID, "visibility": "public"}
        with patch("pathlib.Path.read_text", return_value=json.dumps(row)), \
             patch("tools.check_projection_visibility.check_one", return_value="http_401"):
            result = verify([CATALOG], MagicMock())
        self.assertEqual(result["catalog"]["typed_public_unconfirmed"], 1)

    def test_listings_use_fresh_anonymous_nonpaginated_evidence(self):
        op = MagicMock()
        reply = op.open.return_value.__enter__.return_value
        reply.geturl.side_effect = lambda: op.open.call_args.args[0].full_url
        reply.status = 200
        reply.headers = {}
        reply.read.return_value = json.dumps([{"id": ID, "private": False}]).encode()
        with patch("tools.check_projection_visibility.check_one", return_value="confirmed"):
            keys = public_keys(op)
        self.assertIn(("spaces", "SZLHOLDINGS/README"), keys)
        self.assertEqual(len(keys), 5)
        for call in op.open.call_args_list:
            self.assertFalse(call.args[0].has_header("Authorization"))
            self.assertIn("&ts=", call.args[0].full_url)
        reply.headers = {"Link": "next page"}
        with self.assertRaises(ValueError):
            public_keys(op)
        reply.headers = {}
        reply.read.return_value = json.dumps([{"id": ID, "private": 0}]).encode()
        with self.assertRaises(ValueError):
            public_keys(op)
