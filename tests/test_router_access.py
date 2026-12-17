"""The router accepts only requests addressed to this Mac, so a web page on another
site (for example through DNS rebinding) cannot drive the local models."""
import http.client
import importlib.util
import os
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("router", os.path.join(ROOT, "lib", "router.py"))
router = importlib.util.module_from_spec(spec)
spec.loader.exec_module(router)


class AccessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def no_load(name):  # a test must never start a real model server
            raise RuntimeError("loading is disabled in tests")
        router.acquire = no_load
        cls.server = router.http.server.ThreadingHTTPServer(("127.0.0.1", 0), router.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def status(self, method="GET", path="/local/status", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=b"{}" if method == "POST" else None, headers=headers or {})
        code = conn.getresponse().status
        conn.close()
        return code

    def test_local_host_allowed(self):
        self.assertEqual(self.status(), 200)
        self.assertEqual(self.status(headers={"Host": f"localhost:{self.port}"}), 200)

    def test_other_host_refused(self):
        self.assertEqual(self.status(headers={"Host": "evil.example"}), 403)
        self.assertEqual(self.status("POST", "/local/load", {"Host": f"evil.example:{self.port}"}), 403)

    def test_other_origin_refused(self):
        self.assertEqual(self.status("POST", "/local/load", {"Origin": "https://evil.example"}), 403)


if __name__ == "__main__":
    unittest.main()
