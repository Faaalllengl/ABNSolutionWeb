import http.client
import sqlite3
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import server


class StaticFileSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        for name in server.PUBLIC_STATIC_FILES:
            (self.root / name).write_text("public", encoding="utf-8")
        self.root_patch = patch.object(server, "ROOT", self.root)
        self.root_patch.start()
        self.test_db = self.root / "audit-test.db"
        conn = sqlite3.connect(self.test_db)
        try:
            conn.execute("CREATE TABLE identification_acts (act_id INTEGER PRIMARY KEY, name TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            conn.commit()
        finally:
            conn.close()
        self.db_patch = patch.object(server, "DB_PATH", self.test_db)
        self.db_patch.start()
        @contextmanager
        def closed_db_connection():
            conn = sqlite3.connect(server.DB_PATH)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

        self.connection_patch = patch.object(server, "db_connection", closed_db_connection)
        self.connection_patch.start()
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
        self.connection_patch.stop()
        self.db_patch.stop()
        self.root_patch.stop()
        self.temp_dir.cleanup()

    def request(self, path, method="GET", headers=None, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        result = response.status, response.getheader("Content-Type")
        response.read()
        connection.close()
        return result

    def raw_request(self, path, method, headers, body=b""):
        connection = http.client.HTTPConnection("127.0.0.1", self.port)
        connection.putrequest(method, path)
        for name, value in headers.items():
            connection.putheader(name, value)
        connection.endheaders(body)
        response = connection.getresponse()
        status = response.status
        response.read()
        connection.close()
        return status

    def test_private_and_malformed_paths_are_not_served(self):
        paths = (
            "/.env", "/data/abn_solution.db", "/server.py", "/schema.sql",
            "/../.env", "/%2e%2e/.env", "/%2E%2E%2f.env", "/.ENV",
            "/data/", "/.git/config", "/file:stream", "/%00.env",
            "/%5c..%5c.env", "/services/", "/api/", "/tests/",
            "/DockGeneratorModule/", "/ABNSolutionMD/",
        )
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)

    def test_only_explicit_public_files_are_served_with_extension_mime(self):
        for name in server.PUBLIC_STATIC_FILES:
            with self.subTest(name=name):
                status, content_type = self.request("/" + name)
                self.assertEqual(status, 200)
                if name.endswith(".js"):
                    self.assertTrue(content_type.startswith(("text/javascript", "application/javascript")))
                elif name.endswith(".css"):
                    self.assertTrue(content_type.startswith("text/css"))
                else:
                    self.assertTrue(content_type.startswith("text/html"))

    def test_root_serves_index_page(self):
        self.assertEqual(self.request("/")[0], 200)

    def test_absolute_request_target_is_rejected(self):
        target = f"http://127.0.0.1:{self.port}/index.html"
        self.assertEqual(self.raw_request(target, "GET", {}), 404)

    def test_public_symlink_is_not_followed(self):
        actual_is_symlink = Path.is_symlink

        def reports_public_file_as_symlink(path):
            return path == self.root / "app.js" or actual_is_symlink(path)

        with patch.object(Path, "is_symlink", reports_public_file_as_symlink):
            self.assertEqual(self.request("/app.js")[0], 404)

    def test_gitignore_excludes_environment_and_sqlite_files(self):
        ignore_text = (Path(server.__file__).parent / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".env", ignore_text)
        self.assertIn("*.db", ignore_text)
        self.assertIn("*.sqlite", ignore_text)
        self.assertIn("*.sqlite3", ignore_text)

    def test_foreign_origin_is_blocked_for_all_mutation_methods(self):
        headers = {"Origin": f"http://evil.example:{self.port}", "Content-Type": "application/json"}
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                self.assertEqual(self.request("/not-a-route", method, headers)[0], 403)

    def test_foreign_host_is_blocked(self):
        headers = {
            "Host": f"evil.example:{self.port}",
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "application/json",
        }
        self.assertEqual(self.request("/not-a-route", "POST", headers)[0], 403)

    def test_simple_content_type_is_rejected(self):
        headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "text/plain",
        }
        self.assertEqual(self.request("/not-a-route", "POST", headers, "x")[0], 415)

    def test_allowed_origin_and_referer_fallback_reach_route(self):
        good_origin = {
            "Origin": f"http://localhost:{self.port}",
            "Content-Type": "application/json",
        }
        self.assertEqual(self.request("/api/identification-acts", "POST", good_origin, '{"name":"Audit test"}')[0], 200)
        conn = sqlite3.connect(self.test_db)
        try:
            self.assertEqual(conn.execute("SELECT name FROM identification_acts").fetchone()[0], "Audit test")
        finally:
            conn.close()
        referer = {
            "Referer": f"http://127.0.0.1:{self.port}/index.html",
            "Content-Type": "application/json",
        }
        self.assertEqual(self.request("/not-a-route", "POST", referer, "{}")[0], 404)

    def test_bodyless_delete_does_not_require_content_length_or_json_type(self):
        headers = {"Origin": f"http://127.0.0.1:{self.port}"}
        self.assertEqual(self.request("/not-a-route", "DELETE", headers)[0], 404)

    def test_multipart_upload_also_checks_origin_before_parsing(self):
        headers = {
            "Origin": f"http://evil.example:{self.port}",
            "Content-Type": "multipart/form-data; boundary=abc",
        }
        self.assertEqual(self.request("/api/orders/import", "POST", headers, "")[0], 403)

    def test_missing_and_invalid_content_length_are_rejected_before_body_read(self):
        headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "application/json",
        }
        self.assertEqual(self.raw_request("/api/base-update/template", "POST", headers), 411)
        headers["Content-Length"] = "not-a-number"
        self.assertEqual(self.raw_request("/api/base-update/template", "POST", headers), 400)

    def test_oversized_json_and_multipart_are_rejected_before_parsing(self):
        json_headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "application/json",
            "Content-Length": str(server.MAX_JSON_BODY_BYTES + 1),
        }
        self.assertEqual(self.raw_request("/api/base-update/template", "POST", json_headers), 413)
        multipart_headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "multipart/form-data; boundary=abc",
            "Content-Length": str(server.MAX_DATA_IMPORT_BYTES + 1),
        }
        self.assertEqual(self.raw_request("/api/orders/import", "POST", multipart_headers), 413)

    def test_multipart_parser_rejects_file_with_wrong_signature(self):
        boundary = "audit-boundary"
        payload = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="orders.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
            "not a PDF\r\n"
            f"--{boundary}--\r\n"
        ).encode("ascii")
        headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        }
        self.assertEqual(self.request("/api/orders/import", "POST", headers, payload)[0], 400)
        self.assertFalse((self.root / "data").exists())

    def test_database_restore_route_is_not_exposed(self):
        headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "application/json",
        }
        self.assertEqual(self.request("/api/database/import", "POST", headers, "not sqlite")[0], 404)


if __name__ == "__main__":
    unittest.main()
