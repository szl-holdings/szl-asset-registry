"""No network or authentication needed."""
import json
import unittest
from unittest.mock import MagicMock
from urllib.error import HTTPError

from tools.check_new_hub_visibility import additions, verify

FIXTURE = {"type": "models", "id": "SZLHOLDINGS/sample", "private": False, "method": "name"}


class VisibilityTests(unittest.TestCase):
    def test_newly_public_including_cross_type_twins(self):
        base = [{**FIXTURE, "private": True}]
        head = [FIXTURE, {**FIXTURE, "type": "datasets"}, {**FIXTURE, "type": "spaces", "private": True}]
        self.assertEqual(additions(base, head), {("models", FIXTURE["id"]), ("datasets", FIXTURE["id"])})

    def test_invalid_rows_fail_before_network(self):
        op = MagicMock()
        for edit in [{"id": v} for v in ("outside/name", "SZLHOLDINGS/a/b", "SZLHOLDINGS/a\n",
                                         "SZLHOLDINGS/../bad", "SZLHOLDINGS/.git")] + [
                {"type": "model"}, {"private": 0}, {"private": "false"}]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                verify([], [{**FIXTURE, **edit}], op)
        with self.assertRaises(ValueError):
            verify([], [FIXTURE, dict(FIXTURE)], op)
        op.open.assert_not_called()

    def test_unchanged_or_more_restrictive_needs_no_lookup(self):
        op = MagicMock()
        self.assertEqual(verify([FIXTURE], [FIXTURE], op), {})
        self.assertEqual(verify([FIXTURE], [{**FIXTURE, "private": True}], op), {})
        op.open.assert_not_called()

    def test_no_credentials_and_exact_visibility_required(self):
        op = MagicMock()
        response = op.open.return_value.__enter__.return_value
        response.status = 200
        response.geturl.return_value = "https://huggingface.co/api/models/" + FIXTURE["id"] + "?expand=private"
        for data in (FIXTURE, {}, [], {**FIXTURE, "id": "SZLHOLDINGS/elsewhere"},
                     {**FIXTURE, "private": 0}, {**FIXTURE, "private": True}):
            response.read.return_value = json.dumps(data).encode()
            counts = verify([], [FIXTURE], op)
            self.assertEqual("confirmed" in counts, data is FIXTURE)
            self.assertNotIn(FIXTURE["id"], str(counts))
            self.assertFalse(op.open.call_args.args[0].has_header("Authorization"))

    def test_no_retry_on_denial_and_stop_on_throttle(self):
        for code in (401, 403, 404, 429):
            op = MagicMock()
            op.open.side_effect = HTTPError("https://example.invalid", code, "denied", {}, None)
            rows = [FIXTURE, {**FIXTURE, "type": "spaces"}]
            count = 1 if code == 429 else 2
            self.assertEqual(verify([], rows, op), {f"http_{code}": count})
            self.assertEqual(op.open.call_count, count)
