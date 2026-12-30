"""Platform layer self-test packaged as a pure-Python wheel for the M6.4 spike."""

from __future__ import annotations

import base64
import os
import threading
import time

PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _wait_running(android, expected: bool, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while android.is_foreground_running() is not expected and time.time() < deadline:
        time.sleep(0.05)
    return android.is_foreground_running() is expected


def selftest() -> str:
    import pymobile_android as android

    package = android.package_name()
    assert isinstance(package, str) and package, package
    files_dir = android.files_dir()
    cache_dir = android.cache_dir()
    assert os.path.isdir(files_dir), files_dir
    assert os.path.isdir(cache_dir), cache_dir
    sdk = android.sdk_int()
    assert sdk >= 24, sdk
    network = android.is_network_connected()
    assert isinstance(network, bool), network
    assert android.notifications_enabled() is True

    assert android.has_permission("android.permission.INTERNET") is True
    assert android.has_permission("android.permission.CAMERA") is False
    sync_results = []
    ok = android.request_permission(
        "android.permission.INTERNET",
        lambda permission, granted, denied: sync_results.append(
            (permission, granted, denied)
        ),
    )
    assert ok is True
    assert sync_results == [("android.permission.INTERNET", True, False)], sync_results

    async_event = threading.Event()
    async_results = []

    def on_async(permission, granted, denied):
        async_results.append((permission, granted, denied))
        async_event.set()

    assert android.request_permission("android.permission.RECORD_AUDIO", on_async) is True
    if not async_event.is_set():
        assert async_event.wait(15.0), "async permission callback timed out"
    assert async_results, "async permission callback missing"
    assert async_results[0][0] == "android.permission.RECORD_AUDIO", async_results
    assert async_results[0][1] is False, async_results

    share_path = os.path.join(files_dir, "platform-share.txt")
    with open(share_path, "w", encoding="utf-8") as handle:
        handle.write("hello pymobile platform")
    share_uri = android.content_uri(share_path)
    expected_uri = "content://%s.pymobile.runtime.files/f/platform-share.txt" % package
    assert share_uri == expected_uri, (share_uri, expected_uri)
    try:
        android.content_uri("/system/build.prop")
        raise AssertionError("outside path should be rejected")
    except ValueError:
        pass

    png_path = os.path.join(files_dir, "platform-test.png")
    with open(png_path, "wb") as handle:
        handle.write(base64.b64decode(PNG_BASE64))
    media_name = "pymobile-platform-test-%d.png" % int(time.time() * 1000)
    media_uri = android.save_to_gallery(
        png_path, media_name, "image/png", "PymobileTest"
    )
    assert media_uri.startswith("content://media/"), media_uri

    assert android.is_foreground_running() is False
    cancel_event = threading.Event()
    cancel_jobs = []

    def on_cancel(job_id):
        cancel_jobs.append(job_id)
        cancel_event.set()

    android.set_foreground_cancel_listener(on_cancel)
    assert android.start_foreground("job-platform", "Pymobile platform", "Running") is True
    assert _wait_running(android, True), "foreground service did not start"
    assert (
        android.update_foreground("job-platform", "Pymobile platform", "Updated") is True
    )
    assert android.cancel_foreground() is True
    if not cancel_event.is_set():
        assert cancel_event.wait(10.0), "foreground cancel callback timed out"
    assert cancel_jobs == ["job-platform"], cancel_jobs
    assert _wait_running(android, False), "foreground service did not stop after cancel"
    android.set_foreground_cancel_listener(None)
    assert android.start_foreground("job-platform-2", "Pymobile platform", "Again") is True
    assert _wait_running(android, True), "foreground service did not restart"
    android.stop_foreground()
    assert _wait_running(android, False), "foreground service did not stop"

    posted = android.notify("Pymobile platform", "Notification body")
    assert posted is True, posted
    share_launched = android.share_file(share_path, "text/plain", "Pymobile platform")
    assert share_launched is True, share_launched

    return (
        "package=%s files=ok cache=ok sdk=%d network=%s notifications=%s "
        "permissions=ok service=ok share=ok+launched media_uri=%s"
        % (package, sdk, network, posted, media_uri)
    )
