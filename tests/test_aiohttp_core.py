from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples" / "aiohttp_core" / "src"))

from aiohttp_core import api, service  # noqa: E402


def request(method: str, url: str, *, token: str | None = None):
    req = urllib.request.Request(url, method=method)
    if token is not None:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read().decode("utf-8"))
        finally:
            error.close()


class AiohttpCoreServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.token = "secret-token"
        self.port = service.start(self.tmp.name, self.token)
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        service.stop()

    def test_health_and_version(self):
        status, payload = request("GET", f"{self.base}/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["version"], service.version())
        self.assertEqual(payload["version"], "0.1.0")
        self.assertIn("python", payload)

    def test_probe_requires_bearer_token(self):
        status, payload = request("GET", f"{self.base}/api/v1/probe")
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "unauthorized")

    def test_probe_endpoint_uses_typed_api(self):
        with mock.patch.object(service, "probe", return_value="aiohttp=test") as probe:
            status, payload = request(
                "GET", f"{self.base}/api/v1/probe", token=self.token
            )
        self.assertEqual(status, 200)
        self.assertEqual(payload["result"], "aiohttp=test")
        probe.assert_called_once_with()

    def test_api_wrapper_delegates_to_service(self):
        with mock.patch.object(api, "_probe", return_value="wrapped") as probe:
            self.assertEqual(api.probe(), "wrapped")
        probe.assert_called_once_with()

    def test_probe_endpoint_reports_failure(self):
        with mock.patch.object(service, "probe", side_effect=RuntimeError("boom")):
            status, payload = request(
                "GET", f"{self.base}/api/v1/probe", token=self.token
            )
        self.assertEqual(status, 500)
        self.assertIn("boom", payload["error"])

    def test_start_validation_and_second_start(self):
        self.assertEqual(service.start(self.tmp.name, "other"), self.port)
        service.stop()
        with self.assertRaises(ValueError):
            service.start("", "token")
        with self.assertRaises(ValueError):
            service.start(self.tmp.name, "")
        service.start(self.tmp.name, self.token)


if __name__ == "__main__":
    unittest.main()
