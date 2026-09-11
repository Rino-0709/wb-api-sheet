"""Linux-only deployment tests; no real SSH or production files are used."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if os.name == "nt":
    raise unittest.SkipTest("Backup deployment tests require Linux fcntl/resource")

spec = importlib.util.spec_from_file_location("pull", Path(__file__).with_name("pull-encrypted.py"))
pull = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pull)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        for name, value in (("DIRECTORY", root), ("TARGET", root / "backup.age"),
                            ("META", root / "source.json")):
            patcher = patch.object(pull, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        pull.TARGET.write_bytes(b"previous-backup")
        self.info = {"mtime_ns": 1, "size": 5}
        patcher = patch.object(pull, "source_info", return_value=self.info)
        self.source = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(pull.shutil, "disk_usage", return_value=SimpleNamespace(free=10 * 1024**3))
        self.space = patcher.start()
        self.addCleanup(patcher.stop)

    def retained(self):
        self.assertEqual(pull.TARGET.read_bytes(), b"previous-backup")
        self.assertFalse((pull.DIRECTORY / ".download.tmp").exists())

    def test_unchanged_skips_transfer(self):
        pull.META.write_text(json.dumps(self.info))
        with patch.object(pull.subprocess, "run") as run:
            pull.pull()
            run.assert_not_called()
        self.retained()

    def test_low_space_preserves_copy(self):
        self.space.return_value.free = 1
        with self.assertRaises(RuntimeError):
            pull.pull()
        self.retained()

    def test_failed_transfer_preserves_copy(self):
        with patch.object(pull.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "ssh")):
            with self.assertRaises(subprocess.CalledProcessError):
                pull.pull()
        self.retained()

    def test_invalid_header_preserves_copy(self):
        with patch.object(pull.subprocess, "run", side_effect=lambda *a, **kw: kw["stdout"].write(b"not encrypted")):
            with self.assertRaises(RuntimeError):
                pull.pull()
        self.retained()

    def test_changed_source_preserves_copy(self):
        self.source.side_effect = [self.info, {"mtime_ns": 2, "size": 5}]
        with patch.object(pull.subprocess, "run", side_effect=self.write_encrypted):
            with self.assertRaises(RuntimeError):
                pull.pull()
        self.retained()

    @staticmethod
    def write_encrypted(*args, **kwargs):
        kwargs["stdout"].write(b"age-encryption.org/v1\n" + b"x" * 100)

    def test_success_replaces_copy_and_metadata(self):
        with patch.object(pull.subprocess, "run", side_effect=self.write_encrypted):
            pull.pull()
        self.assertTrue(pull.TARGET.read_bytes().startswith(b"age-encryption.org/v1\n"))
        self.assertEqual(json.loads(pull.META.read_text()), self.info)


if __name__ == "__main__":
    unittest.main()
