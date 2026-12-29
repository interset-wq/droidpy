from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples" / "icrawler_core" / "src"))

from icrawler_core import service  # noqa: E402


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
            content_type = response.headers.get("Content-Type", "")
            if "application/json" in content_type:
                return response.status, json.loads(raw.decode("utf-8"))
            return response.status, raw
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read().decode("utf-8"))
        finally:
            error.close()


class FakeSignal:
    def __init__(self):
        self.values: dict[str, object] = {}

    def set(self, **kwargs):
        self.values.update(kwargs)

    def get(self, key):
        return self.values.get(key)


class FakeImageDownloader:
    def __init__(self, thread_num, signal, session, storage, tracker=None):
        self.thread_num = thread_num
        self.signal = signal
        self.session = session
        self.storage = storage
        self.tracker = tracker
        self.req_timeout = None
        self.max_retry = None
        self.reach_checks = 0

    def start(self, *args, **kwargs):
        self.req_timeout = kwargs.get("req_timeout")
        self.max_retry = kwargs.get("max_retry")

    def reach_max_num(self):
        self.reach_checks += 1
        if self.tracker is not None and self.tracker.is_cancelled():
            self.signal.set(reach_max_num=True)
            return True
        return bool(self.signal.get("reach_max_num"))

    def process_meta(self, task):
        pass


class FakeBingCrawler:
    fail_with: str | None = None
    count: int | None = None
    gate: threading.Event | None = None
    entered: threading.Event | None = None
    hold: float | None = None
    calls: list[dict] = []

    def __init__(
        self,
        downloader_cls=None,
        downloader_threads=1,
        storage=None,
        log_level=None,
        extra_downloader_args=None,
        **kwargs,
    ):
        self.downloader_cls = downloader_cls
        self.storage = storage
        self.extra = extra_downloader_args or {}
        self.signal = FakeSignal()
        self.downloader_threads = downloader_threads

    def crawl(self, keyword, max_num=1000, **kwargs):
        cls = type(self)
        if cls.fail_with:
            raise RuntimeError(cls.fail_with)
        downloader = self.downloader_cls(
            self.downloader_threads, self.signal, None, self.storage, **self.extra
        )
        downloader.start(max_num=max_num, file_idx_offset=0)
        cls.calls.append(
            {
                "keyword": keyword,
                "max_num": max_num,
                "req_timeout": downloader.req_timeout,
                "max_retry": downloader.max_retry,
            }
        )
        if cls.entered is not None:
            cls.entered.set()
        root = Path(self.storage["root_dir"])
        root.mkdir(parents=True, exist_ok=True)
        count = max_num if cls.count is None else min(max_num, cls.count)
        for i in range(1, count + 1):
            if downloader.reach_max_num():
                break
            name = f"{i:06d}.jpg"
            (root / name).write_bytes(b"\xff\xd8\xff\xe0" + b"jpeg" * (i + 2))
            downloader.tracker.on_file(name, (100 + i, 200 + i), f"https://img.invalid/{i}.jpg")
            if cls.gate is not None and i == 1:
                while not cls.gate.wait(0.02):
                    if downloader.reach_max_num():
                        return
        if cls.hold is not None:
            # Simulate slow image hosts that keep icrawler's threads alive
            # after all requested files have already been stored.
            deadline = time.time() + cls.hold
            while time.time() < deadline and not downloader.reach_max_num():
                time.sleep(0.01)


class FakeBaiduCrawler(FakeBingCrawler):
    calls: list[dict] = []


def fake_icrawler_module():
    module = types.SimpleNamespace()
    module.__version__ = "fake-1.0"
    module.ImageDownloader = FakeImageDownloader
    module.builtin = types.SimpleNamespace(
        BingImageCrawler=FakeBingCrawler,
        BaiduImageCrawler=FakeBaiduCrawler,
    )
    return module


class ValidationTests(unittest.TestCase):
    def test_query_validation(self):
        self.assertEqual(service._validate_query("  snowy peak  "), "snowy peak")
        self.assertEqual(service._validate_query("\u96ea\u5c71"), "\u96ea\u5c71")
        for bad in (None, "", "   ", "x" * (service.MAX_QUERY_CHARS + 1), "a\nb", 7):
            with self.assertRaises(service._UserError):
                service._validate_query(bad)

    def test_engine_validation(self):
        self.assertEqual(service._validate_engine(None), "bing")
        self.assertEqual(service._validate_engine(""), "bing")
        self.assertEqual(service._validate_engine(" Baidu "), "baidu")
        for bad in ("google", 1, ["bing"]):
            with self.assertRaises(service._UserError):
                service._validate_engine(bad)

    def test_limit_validation(self):
        self.assertEqual(service._validate_limit(None), service.DEFAULT_LIMIT)
        self.assertEqual(service._validate_limit(1), 1)
        self.assertEqual(service._validate_limit(service.MAX_LIMIT), service.MAX_LIMIT)
        for bad in (0, -3, service.MAX_LIMIT + 1, "12", 1.5, True):
            with self.assertRaises(service._UserError):
                service._validate_limit(bad)

    def test_mime_and_safe_names(self):
        self.assertEqual(service._mime_for_ext("JPG"), "image/jpeg")
        self.assertEqual(service._mime_for_ext("webp"), "image/webp")
        self.assertEqual(service._mime_for_ext("bin"), "application/octet-stream")
        self.assertEqual(service._ext_of("000001.JPG"), "jpg")
        self.assertEqual(service._ext_of("noext"), "")
        self.assertTrue(service._is_safe_name("000001.jpg"))
        for bad in ("../x.jpg", "a/b.jpg", "", None, ".hidden", "a b.jpg"):
            self.assertFalse(service._is_safe_name(bad))


class FakeIcrawlerServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._real_icrawler = service._icrawler
        service._icrawler = fake_icrawler_module
        FakeBingCrawler.fail_with = None
        FakeBingCrawler.count = None
        FakeBingCrawler.gate = None
        FakeBingCrawler.entered = None
        FakeBingCrawler.hold = None
        FakeBingCrawler.calls = []
        FakeBaiduCrawler.calls = []
        self.token = "secret-token"
        self.port = service.start(self.tmp.name, self.token)
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        service.stop()
        service._icrawler = self._real_icrawler

    def _wait_job(self, job_id, states=("finished", "error", "cancelled"), timeout=5):
        deadline = time.time() + timeout
        payload = None
        while time.time() < deadline:
            status, payload = request(
                "GET", f"{self.base}/api/v1/search/{job_id}", token=self.token
            )
            self.assertEqual(status, 200)
            if payload["job"]["state"] in states:
                return payload["job"]
            time.sleep(0.02)
        self.fail(f"search job did not reach a terminal state: {payload}")

    def _start_search(self, **body):
        payload = {"query": "cat", **body}
        status, response = request("POST", f"{self.base}/api/v1/search", token=self.token, body=payload)
        self.assertEqual(status, 202, response)
        return response["job"]

    def test_health_requires_no_token_and_reports_versions(self):
        status, payload = request("GET", f"{self.base}/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["icrawler"], "fake-1.0")
        self.assertEqual(payload["version"], service.version())
        self.assertEqual(payload["engines"], ["bing", "baidu"])
        self.assertEqual(payload["max_limit"], service.MAX_LIMIT)
        self.assertEqual(payload["library_count"], 0)

    def test_api_requires_bearer_token(self):
        for method, path in (
            ("GET", "/api/v1/library"),
            ("POST", "/api/v1/search"),
            ("GET", "/api/v1/search/abc"),
            ("DELETE", "/api/v1/library/abc"),
        ):
            status, _ = request(method, f"{self.base}{path}", body={} if method == "POST" else None)
            self.assertEqual(status, 401)
            status, _ = request(
                method, f"{self.base}{path}", token="wrong", body={} if method == "POST" else None
            )
            self.assertEqual(status, 401)

    def test_search_rejects_bad_input(self):
        cases = [
            ({"query": ""}, "query is required"),
            ({"query": "   "}, "query is required"),
            ({"query": 5}, "query is required"),
            ({"query": "cat", "engine": "google"}, "engine must be one of"),
            ({"query": "cat", "limit": 0}, "limit must be an integer"),
            ({"query": "cat", "limit": 61}, "limit must be an integer"),
            ({"query": "cat", "limit": "12"}, "limit must be an integer"),
            ({"query": "cat", "limit": True}, "limit must be an integer"),
        ]
        for body, expected in cases:
            status, payload = request("POST", f"{self.base}/api/v1/search", token=self.token, body=body)
            self.assertEqual(status, 400, body)
            self.assertIn(expected, payload["error"])
        self.assertEqual(FakeBingCrawler.calls, [])

    def test_search_lifecycle_lists_images_and_serves_content(self):
        job = self._start_search(query="  cat  ", limit=3)
        self.assertIn(job["state"], ("queued", "searching", "finished"))
        finished = self._wait_job(job["id"])
        self.assertEqual(finished["state"], "finished", finished)
        self.assertEqual(finished["query"], "cat")
        self.assertEqual(finished["engine"], "bing")
        self.assertEqual(finished["limit"], 3)
        self.assertEqual(finished["found"], 3)
        self.assertEqual([image["index"] for image in finished["images"]], [1, 2, 3])
        first = finished["images"][0]
        self.assertEqual(first["width"], 101)
        self.assertEqual(first["height"], 201)
        self.assertEqual(first["bytes"], len(b"\xff\xd8\xff\xe0" + b"jpeg" * 3))
        self.assertFalse(first["saved"])
        self.assertEqual(
            FakeBingCrawler.calls[-1],
            {"keyword": "cat", "max_num": 3, "req_timeout": 8, "max_retry": 2},
        )

        status, raw = request("GET", f"{self.base}/api/v1/search/{job['id']}/images/1", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"\xff\xd8\xff\xe0" + b"jpeg" * 3)

        status, payload = request("GET", f"{self.base}/api/v1/search/{job['id']}/images/9", token=self.token)
        self.assertEqual(status, 404)
        status, payload = request("GET", f"{self.base}/api/v1/search/{job['id']}/images/abc", token=self.token)
        self.assertEqual(status, 404)
        status, payload = request("GET", f"{self.base}/api/v1/search/nope", token=self.token)
        self.assertEqual(status, 404)

    def test_second_search_cancels_and_cleans_up_previous_search(self):
        FakeBingCrawler.gate = threading.Event()
        FakeBingCrawler.entered = threading.Event()
        first = self._start_search(query="first", limit=3)
        self.assertTrue(FakeBingCrawler.entered.wait(2))
        deadline = time.time() + 2
        while time.time() < deadline:
            status, payload = request("GET", f"{self.base}/api/v1/search/{first['id']}", token=self.token)
            if payload["job"]["found"] >= 1:
                break
            time.sleep(0.02)
        self.assertEqual(payload["job"]["found"], 1)
        first_dir = Path(self.tmp.name) / "icrawler" / "search" / first["id"]
        self.assertTrue((first_dir / "000001.jpg").is_file())

        FakeBingCrawler.gate = None
        FakeBingCrawler.entered = None
        second = self._start_search(query="second", limit=2)
        finished = self._wait_job(second["id"])
        self.assertEqual(finished["state"], "finished", finished)
        self.assertEqual(finished["found"], 2)

        # The old search was cancelled and its cache directory removed.
        status, payload = request("GET", f"{self.base}/api/v1/search/{first['id']}", token=self.token)
        self.assertEqual(payload["job"]["state"], "cancelled")
        self.assertEqual(payload["job"]["found"], 1)
        self.assertFalse(first_dir.exists())
        status, _ = request("GET", f"{self.base}/api/v1/search/{first['id']}/images/1", token=self.token)
        self.assertEqual(status, 404)
        self.assertTrue((Path(self.tmp.name) / "icrawler" / "search" / second["id"]).is_dir())

    def test_cancel_search_keeps_partial_results(self):
        FakeBingCrawler.gate = threading.Event()
        FakeBingCrawler.entered = threading.Event()
        job = self._start_search(query="slow", limit=4)
        self.assertTrue(FakeBingCrawler.entered.wait(2))
        deadline = time.time() + 2
        while time.time() < deadline:
            status, payload = request("GET", f"{self.base}/api/v1/search/{job['id']}", token=self.token)
            if payload["job"]["found"] >= 1:
                break
            time.sleep(0.02)
        status, payload = request(
            "POST", f"{self.base}/api/v1/search/{job['id']}/cancel", token=self.token
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["job"]["state"], "cancelled")
        self.assertEqual(payload["job"]["found"], 1)
        # Give the fake crawler time to notice the cancel flag and exit.
        time.sleep(0.15)
        status, payload = request("GET", f"{self.base}/api/v1/search/{job['id']}", token=self.token)
        self.assertEqual(payload["job"]["state"], "cancelled")
        self.assertEqual(payload["job"]["found"], 1)
        status, raw = request("GET", f"{self.base}/api/v1/search/{job['id']}/images/1", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"\xff\xd8\xff\xe0" + b"jpeg" * 3)
        status, payload = request(
            "POST", f"{self.base}/api/v1/search/nope/cancel", token=self.token
        )
        self.assertEqual(status, 404)

    def test_job_finishes_as_soon_as_limit_is_reached(self):
        FakeBingCrawler.hold = 5.0
        job = self._start_search(query="cat", limit=3)
        started = time.time()
        finished = self._wait_job(job["id"], timeout=1.5)
        self.assertEqual(finished["state"], "finished", finished)
        self.assertEqual(finished["found"], 3)
        self.assertLess(time.time() - started, 1.5)
        self.assertIsNone(finished["error"])
        # The crawler may still report late files while winding down; they must
        # not extend the snapshot and their files are removed.
        job_dir = Path(self.tmp.name) / "icrawler" / "search" / job["id"]
        extra = job_dir / "000004.jpg"
        extra.write_bytes(b"late")
        service._Tracker(job["id"]).on_file(extra.name, (10, 10), "https://img.invalid/4.jpg")
        self.assertFalse(extra.exists())
        status, payload = request("GET", f"{self.base}/api/v1/search/{job['id']}", token=self.token)
        self.assertEqual(payload["job"]["state"], "finished")
        self.assertEqual(payload["job"]["found"], 3)

    def test_failed_search_records_error(self):
        FakeBingCrawler.fail_with = "boom \x1b[31mred\x1b[0m"
        job = self._start_search(query="bad")
        failed = self._wait_job(job["id"])
        self.assertEqual(failed["state"], "error")
        self.assertEqual(failed["error"], "boom red")
        self.assertEqual(failed["images"], [])

    def test_empty_search_finishes_with_no_images(self):
        FakeBingCrawler.count = 0
        job = self._start_search(query="nothing", limit=5)
        finished = self._wait_job(job["id"])
        self.assertEqual(finished["state"], "finished")
        self.assertEqual(finished["found"], 0)
        self.assertEqual(finished["images"], [])

    def test_baidu_engine_is_selectable(self):
        job = self._start_search(query="\u98ce\u666f", engine="baidu", limit=2)
        finished = self._wait_job(job["id"])
        self.assertEqual(finished["state"], "finished", finished)
        self.assertEqual(finished["engine"], "baidu")
        self.assertEqual(FakeBaiduCrawler.calls[-1]["keyword"], "\u98ce\u666f")
        self.assertEqual(len(FakeBaiduCrawler.calls[-1]), 4)

    def test_save_dedupe_list_content_and_delete(self):
        job = self._start_search(query="cat", limit=2)
        finished = self._wait_job(job["id"])
        self.assertEqual(finished["found"], 2)

        status, payload = request(
            "POST", f"{self.base}/api/v1/library", token=self.token, body={"job_id": job["id"], "index": 1}
        )
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["created"])
        item = payload["item"]
        self.assertEqual(item["id"], payload["item"]["id"])
        self.assertRegex(item["id"], r"^[0-9a-f]{12}$")
        self.assertEqual(item["name"], f"{item['id']}.jpg")
        self.assertEqual(item["title"], "cat")
        self.assertEqual(item["query"], "cat")
        self.assertEqual(item["engine"], "bing")
        self.assertEqual((item["width"], item["height"]), (101, 201))
        self.assertEqual(item["mime"], "image/jpeg")
        self.assertEqual(item["ext"], "jpg")
        self.assertNotIn("origin", item)

        status, again = request(
            "POST", f"{self.base}/api/v1/library", token=self.token, body={"job_id": job["id"], "index": 1}
        )
        self.assertEqual(status, 200)
        self.assertFalse(again["created"])
        self.assertEqual(again["item"]["id"], item["id"])

        status, payload = request("GET", f"{self.base}/api/v1/search/{job['id']}", token=self.token)
        self.assertTrue(payload["job"]["images"][0]["saved"])
        self.assertFalse(payload["job"]["images"][1]["saved"])

        status, listed = request("GET", f"{self.base}/api/v1/library", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual([entry["id"] for entry in listed["items"]], [item["id"]])

        status, raw = request("GET", f"{self.base}/api/v1/library/{item['id']}/content", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"\xff\xd8\xff\xe0" + b"jpeg" * 3)

        status, payload = request("DELETE", f"{self.base}/api/v1/library/{item['id']}", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(payload["deleted"], item["id"])
        status, payload = request("DELETE", f"{self.base}/api/v1/library/{item['id']}", token=self.token)
        self.assertEqual(status, 404)
        status, _ = request("GET", f"{self.base}/api/v1/library/{item['id']}/content", token=self.token)
        self.assertEqual(status, 404)
        self.assertFalse((Path(self.tmp.name) / "icrawler" / "library" / item["name"]).exists())

        status, payload = request("GET", f"{self.base}/api/v1/search/{job['id']}", token=self.token)
        self.assertFalse(payload["job"]["images"][0]["saved"])

    def test_save_validates_input_and_missing_resources(self):
        job = self._start_search(query="cat", limit=1)
        self._wait_job(job["id"])
        cases = [
            ({}, "job_id is required"),
            ({"job_id": 5, "index": 1}, "job_id is required"),
            ({"job_id": job["id"]}, "index must be an integer"),
            ({"job_id": job["id"], "index": "1"}, "index must be an integer"),
            ({"job_id": job["id"], "index": True}, "index must be an integer"),
        ]
        for body, expected in cases:
            status, payload = request("POST", f"{self.base}/api/v1/library", token=self.token, body=body)
            self.assertEqual(status, 400, body)
            self.assertIn(expected, payload["error"])
        status, payload = request(
            "POST", f"{self.base}/api/v1/library", token=self.token, body={"job_id": "nope", "index": 1}
        )
        self.assertEqual(status, 404)
        status, payload = request(
            "POST", f"{self.base}/api/v1/library", token=self.token, body={"job_id": job["id"], "index": 2}
        )
        self.assertEqual(status, 404)

    def test_library_persists_across_restart_while_jobs_do_not(self):
        job = self._start_search(query="cat", limit=2)
        finished = self._wait_job(job["id"])
        self.assertEqual(finished["found"], 2)
        status, first = request(
            "POST", f"{self.base}/api/v1/library", token=self.token, body={"job_id": job["id"], "index": 1}
        )
        self.assertEqual(status, 201)
        status, second = request(
            "POST", f"{self.base}/api/v1/library", token=self.token, body={"job_id": job["id"], "index": 2}
        )
        self.assertEqual(status, 201)

        service.stop()
        new_port = service.start(self.tmp.name, self.token)
        self.assertNotEqual(new_port, 0)
        base = f"http://127.0.0.1:{new_port}"
        status, listed = request("GET", f"{base}/api/v1/library", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(
            [entry["id"] for entry in listed["items"]],
            [second["item"]["id"], first["item"]["id"]],
        )
        status, raw = request(
            "GET", f"{base}/api/v1/library/{first['item']['id']}/content", token=self.token
        )
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"\xff\xd8\xff\xe0" + b"jpeg" * 3)
        status, payload = request("GET", f"{base}/api/v1/search/{job['id']}", token=self.token)
        self.assertEqual(status, 404)
        status, payload = request("GET", f"{base}/health")
        self.assertEqual(payload["library_count"], 2)

        # Saved copies survive when the search cache is cleared by a new search.
        status, payload = request("DELETE", f"{base}/api/v1/library/{first['item']['id']}", token=self.token)
        self.assertEqual(status, 200)
        service.stop()
        third_port = service.start(self.tmp.name, self.token)
        base3 = f"http://127.0.0.1:{third_port}"
        status, listed = request("GET", f"{base3}/api/v1/library", token=self.token)
        self.assertEqual([entry["id"] for entry in listed["items"]], [second["item"]["id"]])

    def test_library_ignores_corrupt_entries_on_load(self):
        service.stop()
        base = Path(self.tmp.name) / "icrawler"
        (base / "library").mkdir(parents=True, exist_ok=True)
        (base / "library" / "abc.jpg").write_bytes(b"\xff\xd8\xff\xe0ok")
        (base / "library.json").write_text(
            json.dumps(
                [
                    "not-a-dict",
                    {"id": "missing", "name": "missing.jpg"},
                    {"id": "bad/name", "name": "../escape.jpg"},
                    {"id": "okid", "name": "abc.jpg", "title": "Kept", "width": "wide", "seq": "x"},
                ]
            ),
            encoding="utf-8",
        )
        port = service.start(self.tmp.name, self.token)
        status, listed = request("GET", f"http://127.0.0.1:{port}/api/v1/library", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual([entry["id"] for entry in listed["items"]], ["okid"])
        self.assertEqual(listed["items"][0]["title"], "Kept")
        self.assertEqual(listed["items"][0]["bytes"], 6)
        self.assertEqual(listed["items"][0]["mime"], "image/jpeg")
        self.assertIsNone(listed["items"][0]["width"])


if __name__ == "__main__":
    unittest.main()
