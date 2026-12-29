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
sys.path.insert(0, str(ROOT / "examples" / "qilv_core" / "src"))

import qilv_core  # noqa: E402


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
        self.port = qilv_core.start(self.tmp.name, self.token)
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        qilv_core.stop()

    def test_health_and_version(self) -> None:
        status, payload = request("GET", f"{self.base}/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["version"], qilv_core.version())

    def test_start_is_idempotent(self) -> None:
        self.assertEqual(qilv_core.start(self.tmp.name, self.token), self.port)

    def test_auth_and_tracks_roundtrip(self) -> None:
        status, payload = request("GET", f"{self.base}/api/v1/tracks")
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "unauthorized")

        status, payload = request("GET", f"{self.base}/api/v1/tracks", token="wrong")
        self.assertEqual(status, 401)

        status, payload = request(
            "POST", f"{self.base}/api/v1/tracks", token=self.token, body={"title": "First track"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(payload["title"], "First track")
        self.assertEqual(payload["id"], 1)

        status, payload = request("GET", f"{self.base}/api/v1/tracks", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual([track["title"] for track in payload["tracks"]], ["First track"])

        status, payload = request(
            "POST", f"{self.base}/api/v1/tracks", token=self.token, body={"title": "  "}
        )
        self.assertEqual(status, 400)

    def test_tracks_persist_across_restart(self) -> None:
        request("POST", f"{self.base}/api/v1/tracks", token=self.token, body={"title": "Persisted"})
        qilv_core.stop()

        new_token = "second-token"
        port = qilv_core.start(self.tmp.name, new_token)
        status, payload = request(
            "GET", f"http://127.0.0.1:{port}/api/v1/tracks", token=new_token
        )
        self.assertEqual(status, 200)
        self.assertEqual([track["title"] for track in payload["tracks"]], ["Persisted"])

        status, _ = request("GET", f"http://127.0.0.1:{port}/api/v1/tracks", token=self.token)
        self.assertEqual(status, 401)

    def test_stop_is_safe_when_already_stopped(self) -> None:
        qilv_core.stop()
        qilv_core.stop()


if __name__ == "__main__":
    unittest.main()
