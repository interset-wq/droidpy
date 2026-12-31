from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "droidpy" / "runtime"))

from droidpy.config import ConfigError, load_config  # noqa: E402
from droidpy.extras import (  # noqa: E402
    recovery_helper_source,
    render_extras,
    render_extras_manifest_parts,
)
from droidpy.templates import render_manifest  # noqa: E402
from droidpy_recovery import JobJournal  # noqa: E402


SERVICE = '''\
def start(data_dir, token):
    return 1


def stop():
    pass


def version():
    return "0.1.0"
'''


class ExtrasConfigTests(unittest.TestCase):
    def _write_project(self, root: Path, extras_block: str = "") -> None:
        (root / "src" / "pkg").mkdir(parents=True, exist_ok=True)
        (root / "src" / "pkg" / "__init__.py").write_text(SERVICE, encoding="utf-8")
        (root / "droidpy.toml").write_text(
            '[package]\nname = "pkg"\nversion = "0.1.0"\nmodule = "pkg"\n\n'
            '[android]\nnamespace = "io.droidpy.pkg"\njava_class = "PkgCore"\n'
            'abis = ["x86_64"]\npython_version = "3.14"\n' + extras_block,
            encoding="utf-8",
        )

    def test_defaults_are_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_project(root)
            config = load_config(root)
            self.assertFalse(config.android.extras.enabled)
            self.assertEqual(render_extras(config), {})
            top, app = render_extras_manifest_parts(config)
            self.assertEqual((top, app), ("", ""))
            manifest = render_manifest(config, include_runtime=False)
            self.assertNotIn("<application>", manifest)
            self.assertIn("INTERNET", manifest)
            runtime_manifest = render_manifest(config)
            self.assertIn("DroidpyPlatformService", runtime_manifest)
            self.assertIn("DroidpyFileProvider", runtime_manifest)

    def test_all_extras_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_project(
                root,
                "\n[android.extras]\n"
                "files = true\nmedia_store = true\npermissions = true\n"
                "foreground_service = true\nrecovery = true\n"
                "documents = true\nclipboard = true\nnotifications = true\n"
                "device = true\n",
            )
            config = load_config(root)
            extras = config.android.extras
            self.assertTrue(extras.enabled)
            self.assertTrue(extras.files and extras.media_store and extras.permissions)
            self.assertTrue(extras.foreground_service and extras.recovery)
            self.assertTrue(
                extras.documents and extras.clipboard and extras.notifications and extras.device
            )
            files = render_extras(config)
            self.assertEqual(
                sorted(files),
                [
                    "DroidpyClipboard.java",
                    "DroidpyDevice.java",
                    "DroidpyDocuments.java",
                    "DroidpyFileProvider.java",
                    "DroidpyFiles.java",
                    "DroidpyForegroundService.java",
                    "DroidpyMedia.java",
                    "DroidpyNotifications.java",
                    "DroidpyPermissions.java",
                ],
            )
            for name, source in files.items():
                self.assertTrue(source.startswith("package io.droidpy.pkg;"), name)
                self.assertNotIn("__NS__", source)
                self.assertNotIn("__SUFFIX__", source)
                self.assertNotIn("__NOTIFICATION_ID__", source)
            self.assertIn('AUTHORITY_SUFFIX = ".droidpy.pkg.files"', files["DroidpyFiles.java"])
            self.assertIn("DroidpyFileProvider extends ContentProvider", files["DroidpyFileProvider.java"])
            self.assertIn("MediaStore.Images.Media.EXTERNAL_CONTENT_URI", files["DroidpyMedia.java"])
            self.assertIn("requestPython", files["DroidpyPermissions.java"])
            self.assertIn("DroidpyForegroundService extends Service", files["DroidpyForegroundService.java"])
            self.assertIn("FOREGROUND_SERVICE_TYPE_DATA_SYNC", files["DroidpyForegroundService.java"])
            self.assertIn("ACTION_CANCEL", files["DroidpyForegroundService.java"])
            self.assertIn("notificationsAllowed", files["DroidpyForegroundService.java"])
            self.assertIn("POST_NOTIFICATIONS", files["DroidpyForegroundService.java"])
            self.assertIn("TimeoutListener", files["DroidpyForegroundService.java"])
            self.assertIn("onTimeout(int startId, int foregroundServiceType)", files["DroidpyForegroundService.java"])
            self.assertIn("startForeground rejected", files["DroidpyForegroundService.java"])
            self.assertIn("ACTION_OPEN_DOCUMENT", files["DroidpyDocuments.java"])
            self.assertIn("ACTION_CREATE_DOCUMENT", files["DroidpyDocuments.java"])
            self.assertIn("handleActivityResult", files["DroidpyDocuments.java"])
            self.assertIn("takePersistableUriPermission", files["DroidpyDocuments.java"])
            self.assertIn("openOutputStream", files["DroidpyDocuments.java"])
            self.assertIn("ClipboardManager", files["DroidpyClipboard.java"])
            self.assertIn("ACTION_SEND", files["DroidpyClipboard.java"])
            self.assertIn("NotificationChannel", files["DroidpyNotifications.java"])
            self.assertIn('DEFAULT_CHANNEL_ID = "droidpy_pkg"', files["DroidpyNotifications.java"])
            self.assertIn("BATTERY_PROPERTY_CAPACITY", files["DroidpyDevice.java"])
            self.assertIn("getActiveNetwork", files["DroidpyDevice.java"])
            manifest = render_manifest(config)
            self.assertIn("android.permission.FOREGROUND_SERVICE", manifest)
            self.assertIn("android.permission.POST_NOTIFICATIONS", manifest)
            self.assertIn("WRITE_EXTERNAL_STORAGE", manifest)
            self.assertIn('android:maxSdkVersion="28"', manifest)
            self.assertIn('android:authorities="${applicationId}.droidpy.pkg.files"', manifest)
            self.assertIn("io.droidpy.pkg.DroidpyFileProvider", manifest)
            self.assertIn("io.droidpy.pkg.DroidpyForegroundService", manifest)
            self.assertIn('android:foregroundServiceType="dataSync"', manifest)
            self.assertIn("class JobJournal", recovery_helper_source())

    def test_partial_extras_only_generate_selected_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_project(root, "\n[android.extras]\nfiles = true\n")
            config = load_config(root)
            self.assertEqual(
                sorted(render_extras(config)),
                ["DroidpyFileProvider.java", "DroidpyFiles.java"],
            )
            manifest = render_manifest(config, include_runtime=False)
            self.assertNotIn("FOREGROUND_SERVICE", manifest)
            self.assertIn("DroidpyFileProvider", manifest)
            self._write_project(root, "\n[android.extras]\nclipboard = true\ndevice = true\n")
            config = load_config(root)
            self.assertEqual(
                sorted(render_extras(config)),
                ["DroidpyClipboard.java", "DroidpyDevice.java"],
            )
            manifest = render_manifest(config, include_runtime=False)
            self.assertIn("ACCESS_NETWORK_STATE", manifest)
            self.assertNotIn("POST_NOTIFICATIONS", manifest)

    def test_unknown_extra_and_wrong_type_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_project(root, "\n[android.extras]\nmagic = true\n")
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("unknown key", str(ctx.exception))
            self._write_project(root, '\n[android.extras]\nfiles = "yes"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("must be a boolean", str(ctx.exception))


class RecoveryHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_journal_roundtrip_and_recovery(self) -> None:
        journal = JobJournal(self.root, filename="jobs.json")
        journal.begin("a", kind="download", payload={"title": "Active"}, state="queued")
        journal.begin("b", kind="download", payload={"title": "Done"}, state="queued")
        journal.finish("b", state="finished", progress=1.0)
        journal.update("a", state="downloading", progress=0.5)
        journal.begin("c", kind="search", payload={"title": "Search"}, state="searching")
        journal.begin("d", kind="custom", payload={"title": "Custom"}, state="custom")

        reloaded = JobJournal(self.root, filename="jobs.json")
        interrupted = reloaded.recover()
        self.assertEqual(sorted(item["id"] for item in interrupted), ["a", "c"])
        for item in interrupted:
            self.assertEqual(item["state"], "interrupted")
            self.assertEqual(item["error"], "Interrupted when the app process stopped")
        self.assertEqual(reloaded.get("b")["state"], "finished")
        self.assertEqual(reloaded.get("d")["state"], "custom")
        self.assertEqual(reloaded.get("a")["progress"], 0.5)

        data = json.loads((self.root / "jobs.json").read_text(encoding="utf-8"))
        states = {item["id"]: item["state"] for item in data["jobs"]}
        self.assertEqual(
            states,
            {"a": "interrupted", "b": "finished", "c": "interrupted", "d": "custom"},
        )
        # A second recovery is a no-op.
        self.assertEqual(reloaded.recover(), [])

    def test_running_background_job_recovers_after_process_death(self) -> None:
        journal = JobJournal(self.root, filename="jobs.json")
        journal.begin(
            "bg",
            kind="background",
            payload={"title": "Long job", "source": "sample"},
            state="running",
        )
        journal.update("bg", progress=0.4, stage="encode")
        journal.begin("done", kind="background", state="running")
        journal.finish("done", state="cancelled", error=None)
        journal.begin("failed", kind="background", state="queued")
        journal.finish("failed", state="error", error="boom")
        # A crash can leave a stale temp file next to the real journal.
        (self.root / "jobs.json.tmp").write_text("{truncated", encoding="utf-8")

        # Simulate process death: reload from disk without calling finish().
        reloaded = JobJournal(self.root, filename="jobs.json")
        interrupted = reloaded.recover()
        self.assertEqual([item["id"] for item in interrupted], ["bg"])
        record = reloaded.get("bg")
        self.assertEqual(record["state"], "interrupted")
        self.assertEqual(record["error"], "Interrupted when the app process stopped")
        self.assertEqual(record["progress"], 0.4)
        self.assertEqual(record["stage"], "encode")
        self.assertEqual(record["title"], "Long job")
        self.assertEqual(reloaded.get("done")["state"], "cancelled")
        self.assertEqual(reloaded.get("failed")["state"], "error")
        self.assertEqual(reloaded.get("failed")["error"], "boom")
        self.assertEqual(reloaded.recover(), [])

        # Recovery persists the interrupted state for the next process.
        third = JobJournal(self.root, filename="jobs.json")
        self.assertEqual(third.recover(), [])
        self.assertEqual(third.get("bg")["state"], "interrupted")
        self.assertEqual(third.get("bg")["error"], "Interrupted when the app process stopped")

    def test_custom_active_states(self) -> None:
        journal = JobJournal(self.root, filename="custom.json", active_states=("encoding",))
        journal.begin("a", state="encoding")
        journal.begin("b", state="running")
        reloaded = JobJournal(self.root, filename="custom.json", active_states=("encoding",))
        interrupted = reloaded.recover()
        self.assertEqual([item["id"] for item in interrupted], ["a"])
        self.assertEqual(reloaded.get("b")["state"], "running")

    def test_prune_and_corrupt_file(self) -> None:
        path = self.root / "jobs.json"
        path.write_text("{not json", encoding="utf-8")
        journal = JobJournal(self.root, filename="jobs.json")
        self.assertEqual(journal.all(), [])
        for index in range(6):
            journal.begin(f"job-{index}", state="finished")
        journal.prune(3)
        ids = {item["id"] for item in journal.all()}
        self.assertEqual(len(ids), 3)
        self.assertTrue(ids <= {f"job-{index}" for index in range(6)})
        self.assertTrue(journal.remove(next(iter(ids))))
        self.assertFalse(journal.remove("missing"))


if __name__ == "__main__":
    unittest.main()
