import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ourhome import config, snapsync


def make_tar(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class SnapSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        p = mock.patch.object(config, "SNAPSHOT_DIR", self.tmp)
        p.start()
        self.addCleanup(p.stop)

    def test_extracts_only_base_date(self):
        tar = make_tar({
            "repo-main/snapshots/2026-12-08/neis/a.json": b'{"body":"x"}',
            "repo-main/snapshots/2026-12-09/neis/b.json": b"{}",
            "repo-main/ourhome/tools.py": b"print(1)",
            "repo-main/snapshots/2026-12-08/../../evil.json": b"{}",
        })
        ok = snapsync.sync_once("2026-12-08", "https://example.invalid/x.tar.gz", fetch=lambda u: tar)
        self.assertTrue(ok)
        self.assertTrue((self.tmp / "2026-12-08" / "neis" / "a.json").exists())
        self.assertFalse((self.tmp / "2026-12-09").exists())
        self.assertFalse((self.tmp / "evil.json").exists())
        self.assertFalse(any(p.name.startswith(".") for p in self.tmp.iterdir()))

    def test_not_yet_in_repo(self):
        tar = make_tar({"repo-main/README.md": b"hi"})
        self.assertFalse(snapsync.sync_once("2026-12-08", "u", fetch=lambda u: tar))
        self.assertFalse((self.tmp / "2026-12-08").exists())

    def test_existing_is_never_replaced(self):
        (self.tmp / "2026-12-08").mkdir()
        called = []
        self.assertTrue(snapsync.sync_once("2026-12-08", "u", fetch=lambda u: called.append(u) or b""))
        self.assertEqual(called, [])

    def test_off_without_url(self):
        self.assertFalse(snapsync.sync_once("2026-12-08", ""))


if __name__ == "__main__":
    unittest.main()
