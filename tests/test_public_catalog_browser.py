"""Deterministic offline contract for the loopback public catalog browser."""
import hashlib
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from wsgiref.simple_server import make_server

from tools.browse_public_catalog import (Catalog, CatalogError, SCOPE, app,
                                         query_params)


def row(kind, name, status="SUCCESS", **override):
    result = {
        "asset_kind": kind, "asset_id": f"{kind}:{name}", "name": name,
        "visibility": "public", "catalog_version": "p2-v2",
        "immutable_github_sha": "1" * 40,
        "typed_hub_id_revision": kind.removeprefix("hf_") + ":" + name + "@" + "2" * 40,
        "observed_at": "2026-12-26T12:00:00+00:00",
        "build_test_results": {"status": status, "checks": [{"memo": "NESTED_FIXTURE_VALUE"}]},
        "runtime_state": {"state": "RUNNING", "endpoint": "NESTED_FIXTURE_VALUE"},
        "license_evidence": {"status": "DETECTED"},
        "source_binding_evidence": {"grade": "HOST_BINDING_ALL_CLAIMED_FILES_BYTE_MATCH",
                                    "declared_source_repository": "NESTED_FIXTURE_VALUE"},
    }
    result.update(override)
    return result


class CatalogBrowserTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.p2 = self.root / "registry" / "p2"
        self.p2.mkdir(parents=True)
        (self.root / "data").mkdir()
        self.rows = [
            row("hf_model", "SZLHOLDINGS/shared"),
            row("hf_dataset", "SZLHOLDINGS/shared", status="UNKNOWN"),
            row("github_repo", "szl-holdings/alpha", status="FAILURE"),
            row("github_repo", "szl-holdings/beta", status="PENDING"),
        ]
        self.snapshot(self.rows)

    def snapshot(self, rows, denied=()):
        payload = "".join(json.dumps(r, allow_nan=False) + "\n" for r in rows).encode()
        self.raw_snapshot(payload, denied)

    def raw_snapshot(self, payload, denied=()):
        (self.p2 / "catalog.public.jsonl").write_bytes(payload)
        (self.p2 / "SHA256SUMS").write_text(hashlib.sha256(payload).hexdigest() +
                                            "  catalog.public.jsonl\n", encoding="ascii")
        (self.root / "data" / "public_projection_deny_hashes_20261226.json").write_text(
            json.dumps({"schema": "szl.public-projection-deny-hashes/v1",
                        "denied_id_sha256": list(denied)}), encoding="utf-8")

    def catalog(self):
        return Catalog(self.root)

    def request(self, route="/", query="", method="GET", host="127.0.0.1:8765"):
        response = {}
        env = {"REQUEST_METHOD": method, "PATH_INFO": route, "QUERY_STRING": query,
               "HTTP_HOST": host, "wsgi.input": BytesIO()}
        def start(status, headers):
            response.update(status=status, headers=dict(headers))
        response["body"] = b"".join(app(self.catalog(), 8765)(env, start))
        return response

    def test_distinct_typed_identities_and_bounded_paginated_read(self):
        result = self.catalog().browse(query_params("q=SHARED&limit=1"))
        self.assertEqual(result["filtered_count"], 2)
        self.assertEqual(result["snapshot_count"], 4)
        self.assertEqual(result["items"][0]["kind"], "hf_dataset")
        second = self.catalog().browse(query_params("q=shared&page=2&limit=1"))
        self.assertEqual(second["items"][0]["kind"], "hf_model")
        self.assertEqual(second["items"][0]["revision"], "2" * 40)
        self.assertEqual(self.catalog().browse(query_params("q=shared&page=3&limit=1"))["items"], [])

    def test_api_and_html_agree_on_counts_and_scope(self):
        query = "kind=github_repo&state=FAILURE"
        api = self.request("/api/catalog/v1", query)
        body = json.loads(api["body"])
        self.assertEqual(body["scope"], SCOPE)
        self.assertEqual(body["visibility"], "recorded_public")
        self.assertEqual(body["filtered_count"], 1)
        self.assertEqual(body["items"][0]["name"], "szl-holdings/alpha")
        self.assertEqual(body["items"][0]["revision"], "1" * 40)
        self.assertFalse(body["production_authorization"])
        self.assertFalse(body["live_observation"])
        self.assertFalse(body["mutation_allowed"])
        html = self.request("/", query)["body"].decode()
        self.assertIn("szl-holdings/alpha", html)
        self.assertNotIn("szl-holdings/beta", html)
        self.assertIn("<strong>1</strong> matching rows of 4", html)
        self.assertIn("Dated public projection", html)
        self.assertNotIn("NESTED_FIXTURE_VALUE", html)
        self.assertNotIn(b"NESTED_FIXTURE_VALUE", api["body"])

    def test_unknown_or_unrepresentable_metadata_is_not_promoted(self):
        self.snapshot([row("hf_space", "SZLHOLDINGS/ui", status="unexpected",
                           typed_hub_id_revision="model:SZLHOLDINGS/other@" + "a" * 40,
                           runtime_state={"state": "unexpected"},
                           observed_at="invalid")])
        result = self.catalog().browse(query_params(""))["items"][0]
        self.assertEqual(result["revision"], "UNKNOWN")
        self.assertEqual(result["build_observation"], "UNKNOWN")
        self.assertEqual(result["runtime_observation"], "UNKNOWN")
        self.assertEqual(result["observed_at"], "UNKNOWN")

    def test_invalid_query_is_400_without_echo(self):
        for q in ("limit=0", "limit=101", "limit=1.2", "page=-1", "page=100001",
                  "kind=unknown", "state=GREEN", "page=1&page=2", "db=other",
                  "q=%ff", "q=%0a", "q=%", "q=foo&&kind=hf_kernel",
                  "q=" + "a" * 121):
            with self.subTest(q=q):
                r = self.request("/api/catalog/v1", q)
                self.assertEqual(r["status"], "400 Bad Request")
                self.assertEqual(r["body"], b"Invalid catalog query")

    def test_request_methods_host_and_route_boundary(self):
        for method in ("POST", "PUT", "DELETE", "OPTIONS"):
            r = self.request("/api/catalog/v1", method=method)
            self.assertEqual(r["status"], "405 Method Not Allowed")
            self.assertEqual(r["headers"]["Allow"], "GET, HEAD")
        self.assertEqual(self.request("/unknown")["status"], "404 Not Found")
        self.assertEqual(self.request("/", host="catalog.example")["status"], "400 Bad Request")
        self.assertEqual(self.request("/", host="")["status"], "400 Bad Request")

    def test_head_and_security_headers_are_correct(self):
        for route in ("/", "/api/catalog/v1"):
            get = self.request(route)
            head = self.request(route, method="HEAD")
            self.assertEqual(head["status"], get["status"])
            self.assertEqual(head["headers"], get["headers"])
            self.assertEqual(int(get["headers"]["Content-Length"]), len(get["body"]))
            self.assertEqual(head["body"], b"")
            self.assertEqual(head["headers"]["Cache-Control"], "no-store")
            self.assertEqual(head["headers"]["X-Content-Type-Options"], "nosniff")
            self.assertNotIn("Access-Control-Allow-Origin", head["headers"])

    def test_query_is_html_escaped(self):
        html = self.request("/", "q=%3Cscript%3E%22").get("body").decode()
        self.assertIn("&lt;script&gt;&quot;", html)
        self.assertNotIn("<script>", html)
        self.assertIn('value="&lt;script&gt;&quot;"', html)
        self.assertIn('href="/api/catalog/v1?q=%3Cscript%3E%22&amp;', html)

    def test_tampered_catalog_fails_digest_check(self):
        with (self.p2 / "catalog.public.jsonl").open("ab") as payload:
            payload.write(b"\n")
        with self.assertRaisesRegex(CatalogError, "^catalog digest mismatch$"):
            self.catalog()

    def test_duplicate_manifest_pins_and_nonpublic_rows_refused(self):
        manifest = self.p2 / "SHA256SUMS"
        manifest.write_bytes(manifest.read_bytes() * 2)
        with self.assertRaisesRegex(CatalogError, "missing or ambiguous catalog digest"):
            self.catalog()
        for visibility in ("private", "internal", "UNKNOWN", None):
            self.snapshot([row("hf_model", "SZLHOLDINGS/fixture", visibility=visibility)])
            with self.assertRaisesRegex(CatalogError, "nonpublic or unsupported catalog row"):
                self.catalog()

    def test_bad_identity_and_deny_hash_do_not_leak(self):
        for item in [row("hf_model", "SZLHOLDINGS/fixture", asset_id="hf_dataset:SZLHOLDINGS/fixture"),
                     row("github_repo", "external/fixture"),
                     row("hf_space", "SZLHOLDINGS/../fixture"),
                     row("hf_model", "SZLHOLDINGS/<test>")]:
            self.snapshot([item])
            with self.assertRaisesRegex(CatalogError, "^invalid typed asset identity$"):
                self.catalog()
        digest = hashlib.sha256(b"SZLHOLDINGS/fixture").hexdigest()
        self.snapshot([row("hf_model", "SZLHOLDINGS/fixture")], [digest])
        with self.assertRaisesRegex(CatalogError, "^denied public asset identity$"):
            self.catalog()

    def test_duplicate_typed_rows_and_github_case_alias_rejected(self):
        self.snapshot([self.rows[0], self.rows[0]])
        with self.assertRaisesRegex(CatalogError, "duplicate typed catalog identity"):
            self.catalog()
        self.snapshot([row("github_repo", "szl-holdings/ABC"), row("github_repo", "szl-holdings/abc")])
        with self.assertRaisesRegex(CatalogError, "duplicate typed catalog identity"):
            self.catalog()

    def test_duplicate_json_members_refused(self):
        raw = json.dumps(self.rows[0]).encode()
        for payload in (b'{"visibility":"private",' + raw[1:], raw + b" \xff"):
            self.raw_snapshot(payload)
            with self.assertRaisesRegex(CatalogError, "^invalid catalog JSON$"):
                self.catalog()

    def test_http_roundtrip_on_ephemeral_loopback_port(self):
        catalog = self.catalog()
        with make_server("127.0.0.1", 0, None) as server:
            server.set_app(app(catalog, server.server_port))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            try:
                conn.request("GET", "/api/catalog/v1?kind=hf_model")
                reply = conn.getresponse()
                self.assertEqual(reply.status, 200)
                self.assertEqual(json.loads(reply.read())["filtered_count"], 1)
            finally:
                conn.close()
                server.shutdown()
                thread.join(timeout=2)
                self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
