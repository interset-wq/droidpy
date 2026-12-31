from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples" / "trafilatura_core" / "src"))

from trafilatura_core import api, service  # noqa: E402


def request(method: str, url: str, *, token: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if token is not None:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read().decode("utf-8"))
        finally:
            error.close()


SAMPLE_HTML = "<html><body><article><h1>Demo</h1><p>Hello article</p></article></body></html>"


class FakeTrafilatura:
    __version__ = "fake-2.4.0"
    text: str | None = "# Demo\n\nHello article"
    fetch_result: str | None = SAMPLE_HTML
    metadata_error = False
    calls: list[dict] = []
    fetch_calls: list[str] = []
    fetch_config: list[object] = []

    @classmethod
    def extract(cls, html: str, **kwargs):
        cls.calls.append({"html": html, **kwargs})
        return cls.text

    @classmethod
    def extract_metadata(cls, html: str, default_url: str | None = None):
        if cls.metadata_error:
            raise RuntimeError("metadata bug")
        return types.SimpleNamespace(
            title="Demo title",
            author="Ada",
            date="2026-12-30",
            sitename="Example",
            description="A short excerpt",
            language="en",
            tags=["one", "two", "one"],
            url=default_url,
        )

    @classmethod
    def fetch_url(cls, url: str, config=None):
        cls.fetch_calls.append(url)
        cls.fetch_config.append(config)
        return cls.fetch_result


def fake_module():
    return FakeTrafilatura


class ValidationTests(unittest.TestCase):
    def test_url_validation(self):
        self.assertEqual(service._validate_url(" https://example.com/a "), "https://example.com/a")
        self.assertEqual(service._validate_url("", required=False), "")
        for bad in (None, "", "   ", "ftp://example.com", "example.com", "x" * 3000, "https://a\nb"):
            with self.assertRaises(ValueError):
                service._validate_url(bad)
        self.assertEqual(service._validate_url(None, required=False), "")
        with self.assertRaises(ValueError):
            service._validate_url(7, required=False)

    def test_html_validation(self):
        self.assertEqual(service._validate_html(SAMPLE_HTML), SAMPLE_HTML)
        for bad in (None, "", "   ", 42, "x" * (service.MAX_HTML_CHARS + 1)):
            with self.assertRaises(ValueError):
                service._validate_html(bad)


class FakeTrafilaturaServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._real = service._trafilatura
        service._trafilatura = fake_module
        FakeTrafilatura.text = "# Demo\n\nHello article"
        FakeTrafilatura.fetch_result = SAMPLE_HTML
        FakeTrafilatura.metadata_error = False
        FakeTrafilatura.calls = []
        FakeTrafilatura.fetch_calls = []
        FakeTrafilatura.fetch_config = []
        self.token = "secret-token"
        self.port = service.start(self.tmp.name, self.token)
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        service.stop()
        service._trafilatura = self._real

    def test_health_is_public_and_reports_versions(self):
        status, payload = request("GET", f"{self.base}/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["version"], service.version())
        self.assertEqual(payload["trafilatura"], "fake-2.4.0")
        self.assertIn("python", payload)

    def test_extract_requires_bearer_token(self):
        for headers in (None, "wrong"):
            status, payload = request(
                "POST", f"{self.base}/api/v1/extract", body={"url": "https://example.com"},
                token=headers,
            )
            self.assertEqual(status, 401)
            self.assertEqual(payload["error"], "unauthorized")

    def test_extract_url_returns_article_and_uses_markdown_options(self):
        status, payload = request(
            "POST",
            f"{self.base}/api/v1/extract",
            token=self.token,
            body={"url": " https://example.com/post "},
        )
        self.assertEqual(status, 200, payload)
        article = payload["article"]
        self.assertEqual(article["url"], "https://example.com/post")
        self.assertEqual(article["title"], "Demo title")
        self.assertEqual(article["author"], "Ada")
        self.assertEqual(article["date"], "2026-12-30")
        self.assertEqual(article["sitename"], "Example")
        self.assertEqual(article["excerpt"], "A short excerpt")
        self.assertEqual(article["language"], "en")
        self.assertEqual(article["tags"], ["one", "two"])
        self.assertEqual(article["text"], "# Demo\n\nHello article")
        self.assertEqual(article["char_count"], len(article["text"]))
        self.assertEqual(FakeTrafilatura.fetch_calls, ["https://example.com/post"])
        call = FakeTrafilatura.calls[0]
        self.assertEqual(call["url"], "https://example.com/post")
        self.assertEqual(call["output_format"], "markdown")
        self.assertFalse(call["include_comments"])
        self.assertTrue(call["include_tables"])
        self.assertFalse(call["include_images"])
        self.assertFalse(call["include_links"])
        self.assertFalse(call["favor_recall"])
        self.assertNotIn("config", call)

    def test_extract_html_mode_does_not_fetch(self):
        status, payload = request(
            "POST",
            f"{self.base}/api/v1/extract",
            token=self.token,
            body={"html": SAMPLE_HTML, "url": "https://example.com/base"},
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["article"]["title"], "Demo title")
        self.assertEqual(FakeTrafilatura.fetch_calls, [])
        self.assertNotIn("config", FakeTrafilatura.fetch_config)

    def test_invalid_input_and_json(self):
        cases = [
            ({}, "url or html is required"),
            ({"url": ""}, "url is required"),
            ({"url": "ftp://example.com"}, "url must start"),
            ({"url": 4}, "url must be a string"),
            ({"html": 5}, "html must be a string"),
            ({"html": "x", "url": 5}, "url must be a string"),
        ]
        for body, expected in cases:
            status, payload = request(
                "POST", f"{self.base}/api/v1/extract", token=self.token, body=body
            )
            self.assertEqual(status, 400, body)
            self.assertIn(expected, payload["error"])
        status, payload = request(
            "POST", f"{self.base}/api/v1/extract", token=self.token, body=["not", "object"]
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "json body must be an object")
        status, payload = request("POST", f"{self.base}/api/v1/unknown", token=self.token, body={})
        self.assertEqual(status, 404)

    def test_extraction_failures_return_422(self):
        FakeTrafilatura.text = None
        status, payload = request(
            "POST",
            f"{self.base}/api/v1/extract",
            token=self.token,
            body={"html": SAMPLE_HTML},
        )
        self.assertEqual(status, 422)
        self.assertIn("no main article text", payload["error"])

        FakeTrafilatura.text = "article text"
        FakeTrafilatura.fetch_result = None
        status, payload = request(
            "POST",
            f"{self.base}/api/v1/extract",
            token=self.token,
            body={"url": "https://example.com/post"},
        )
        self.assertEqual(status, 422)
        self.assertIn("could not download", payload["error"])

    def test_api_extract_html_returns_article_and_tolerates_metadata_error(self):
        FakeTrafilatura.metadata_error = True
        article = api.extract_html(SAMPLE_HTML, "")
        self.assertIsNone(article.author)
        self.assertIsNone(article.date)
        self.assertEqual(article.tags, [])
        self.assertEqual(article.title, "")
        self.assertEqual(article.url, "")
        self.assertEqual(article.text, "# Demo\n\nHello article")

        article = api.extract_html(SAMPLE_HTML, "https://example.com/post")
        self.assertEqual(article.url, "https://example.com/post")

    def test_api_extract_validates_before_fetch(self):
        with self.assertRaises(ValueError):
            api.extract("")
        self.assertEqual(FakeTrafilatura.fetch_calls, [])

    def test_start_requires_data_dir_and_token(self):
        service.stop()
        with self.assertRaises(ValueError):
            service.start("", "token")
        with self.assertRaises(ValueError):
            service.start(self.tmp.name, "")
        service.start(self.tmp.name, self.token)

    def test_second_start_returns_existing_port(self):
        self.assertEqual(service.start(self.tmp.name, "another"), self.port)


if __name__ == "__main__":
    unittest.main()
