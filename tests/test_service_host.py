from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples" / "hello_core" / "src"))

import hello_core  # noqa: E402


def request(method: str, url: str, *, token: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if token is not None:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


class ServiceHostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.token = "test-token"
        self.port = hello_core.start(self.tmp.name, self.token)
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        hello_core.stop()

    def test_health_and_version(self) -> None:
        status, payload = request("GET", f"{self.base}/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["version"], hello_core.version())

    def test_start_is_idempotent(self) -> None:
        self.assertEqual(hello_core.start(self.tmp.name, self.token), self.port)

    def test_auth_and_greetings_roundtrip(self) -> None:
        status, payload = request("GET", f"{self.base}/api/v1/greetings")
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "unauthorized")

        status, payload = request("GET", f"{self.base}/api/v1/greetings", token="wrong")
        self.assertEqual(status, 401)

        status, payload = request(
            "POST",
            f"{self.base}/api/v1/greetings",
            token=self.token,
            body={"name": "Android"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(payload, {"id": 1, "message": "Hello, Android!"})

        status, payload = request("GET", f"{self.base}/api/v1/greetings", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(
            payload["greetings"], [{"id": 1, "message": "Hello, Android!"}]
        )

        status, _ = request(
            "POST",
            f"{self.base}/api/v1/greetings",
            token=self.token,
            body={"name": "  "},
        )
        self.assertEqual(status, 400)

    def test_unknown_route(self) -> None:
        status, payload = request("GET", f"{self.base}/missing")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "not found")

    def test_stop_is_safe_when_already_stopped(self) -> None:
        hello_core.stop()
        hello_core.stop()


if __name__ == "__main__":
    unittest.main()
