"""Unit tests for ops_watchdog_backup.py using shared MockHttpServer."""

from __future__ import annotations

import gzip
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from test_helpers import MockHttpServer, ensure_repo_on_path

ensure_repo_on_path()
import ops_watchdog_backup as owb


class TestBackupSafety(unittest.TestCase):
    def test_skip_retention_and_checkin_without_verified_replacements(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "paper_20200101T000000Z.sqlite.gz"
            old.write_bytes(b"prior snapshot")
            os.utime(old, (0, 0))
            for names, days, dry_run in [((), 14, False), (("paper.sqlite",), 14, True),
                                         (("paper.sqlite",), 14, False), ((), 0, False)]:
                with self.subTest(names=names, days=days, dry_run=dry_run):
                    result = owb.run_backup_and_watchdog(
                        db_dir=root, backup_dir=root, db_names=names, retention_days=days,
                        azure_sas_url="", honeybadger_url="", dry_run=dry_run,
                    )
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["pruned_count"], 0)
                    self.assertTrue(old.exists())

    def test_retention_protects_manual_archives_and_invalid_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ["manual.sqlite.gz", "paper_20200231T000000Z.sqlite.gz",
                         "paper_20200101T000000Z.sqlite.gz", "paper_20200101T000000Z.sqlite.gz.sha256"]:
                path = root / name
                path.write_bytes(b"old")
                os.utime(path, (0, 0))
            with self.assertRaises(ValueError):
                owb.prune_old_backups(root, retention_days=0)
            self.assertEqual(len(owb.prune_old_backups(root)), 2)
            self.assertEqual(sorted(p.name for p in root.iterdir()),
                             ["manual.sqlite.gz", "paper_20200231T000000Z.sqlite.gz"])

    def test_source_must_be_initialized_and_distinct_from_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "paper.sqlite"
            src.touch()
            dest = root / "snapshot.sqlite.gz"
            with self.assertRaises(sqlite3.DatabaseError):
                owb.create_sqlite_hot_backup(src, dest)
            self.assertFalse(dest.exists())
            db = sqlite3.connect(src)
            db.execute("CREATE TABLE items (label TEXT)")
            db.close()
            original = src.read_bytes()
            with self.assertRaises(ValueError):
                owb.create_sqlite_hot_backup(src, src)
            self.assertEqual(src.read_bytes(), original)
            with self.assertRaises(ValueError):
                owb.SqliteHotBackuper(chunk_size=0)

    def test_staging_failure_preserves_existing_backup_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dest = root / "paper.sqlite", root / "archive.sqlite.gz"
            db = sqlite3.connect(src)
            db.execute("CREATE TABLE items (label TEXT)")
            db.close()
            dest.write_bytes(b"previous")
            with patch("pathlib.Path.write_text", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    owb.create_sqlite_hot_backup(src, dest)
            self.assertEqual(dest.read_bytes(), b"previous")
            self.assertEqual(sorted(root.iterdir()), [dest, src])


class TestOpsWatchdogBackup(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_dir, self.backup_dir = self.root / "dbs", self.root / "backups"
        self.db_dir.mkdir()
        self.backup_dir.mkdir()
        for db_name in ("console.sqlite", "paper.sqlite"):
            conn = sqlite3.connect(str(self.db_dir / db_name))
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
            conn.execute("INSERT INTO items (label) VALUES (?)", (f"seed-{db_name}",))
            conn.commit()
            conn.close()

        self.fail_put = False
        self.mock_http = MockHttpServer(responder=self._respond)
        self.base_url = self.mock_http.start()

    def _respond(self, method: str, path: str, headers: dict[str, str], body: bytes):
        if method == "PUT":
            return (403, {}, b"") if self.fail_put else (201, {}, b"")
        return (500, {}, b"") if "fail" in path else (200, {}, b"ok")

    def tearDown(self) -> None:
        self.mock_http.stop()
        self._tmp.cleanup()

    def test_hot_backup_gzip_and_sha256_integrity(self) -> None:
        dest = self.backup_dir / "console_test.sqlite.gz"
        res = owb.create_sqlite_hot_backup(self.db_dir / "console.sqlite", dest)
        self.assertEqual(res["integrity"], "ok")
        self.assertEqual(res["sha256"], hashlib.sha256(dest.read_bytes()).hexdigest())
        restored = self.root / "restored.sqlite"
        restored.write_bytes(gzip.decompress(dest.read_bytes()))
        conn = sqlite3.connect(str(restored))
        row = conn.execute("SELECT label FROM items").fetchone()
        conn.close()
        self.assertEqual(row[0], "seed-console.sqlite")

    def test_backup_preserves_source_with_uri_characters(self) -> None:
        src = self.db_dir / "console#archive.sqlite"
        src.write_bytes((self.db_dir / "console.sqlite").read_bytes())
        dest = self.backup_dir / "archive.sqlite.gz"
        owb.create_sqlite_hot_backup(src, dest)
        restored = self.root / "restored.sqlite"
        restored.write_bytes(gzip.decompress(dest.read_bytes()))
        conn = sqlite3.connect(restored)
        try:
            self.assertEqual(conn.execute("SELECT label FROM items").fetchone(), ("seed-console.sqlite",))
        finally:
            conn.close()

    def test_full_orchestrator_uploads_prunes_and_pings_honeybadger(self) -> None:
        stale = self.backup_dir / "console_20200101T000000Z.sqlite.gz"
        stale.write_bytes(b"old")
        unmanaged = self.backup_dir / "other_20200101T000000Z.sqlite.gz"
        unmanaged.write_bytes(b"other")
        old_ts = time.time() - (20 * 86400)
        os.utime(stale, (old_ts, old_ts))
        os.utime(unmanaged, (old_ts, old_ts))

        sas_url = f"{self.base_url}/ym-backups?sv=2024&sig=fakeDummyToken1234567890"  # secret-guard: ignore
        result = owb.run_backup_and_watchdog(
            db_dir=self.db_dir, backup_dir=self.backup_dir, retention_days=14,
            azure_sas_url=sas_url, honeybadger_url=f"{self.base_url}/hb/checkin/abc123", dry_run=False,
        )
        self.assertTrue(result["ok"], msg=f"Errors: {result['errors']}")
        self.assertEqual(result["pruned_count"], 1)
        self.assertFalse(stale.exists())
        self.assertTrue(unmanaged.exists())
        put_reqs = [r for r in self.mock_http.requests if r["method"] == "PUT"]
        self.assertEqual(len(put_reqs), 2)
        self.assertEqual(put_reqs[0]["headers"].get("x-ms-blob-type"), "BlockBlob")
        self.assertIn("REDACTED", result["uploads"][0]["url"])

    def test_failed_upload_skips_honeybadger_ping(self) -> None:
        self.fail_put = True
        previous = self.backup_dir / "paper_20200101T000000Z.sqlite.gz"
        previous.write_bytes(b"old")
        os.utime(previous, (0, 0))
        sas_url = f"{self.base_url}/ym-backups?sv=2024&sig=fakeDummyToken1234567890"  # secret-guard: ignore
        result = owb.run_backup_and_watchdog(
            db_dir=self.db_dir, backup_dir=self.backup_dir,
            azure_sas_url=sas_url, honeybadger_url=f"{self.base_url}/hb/checkin/abc123", dry_run=False,
        )
        self.assertFalse(result["ok"])
        self.assertTrue(previous.exists())
        self.assertTrue(result["watchdog"]["skipped"])
        self.assertEqual(len([r for r in self.mock_http.requests if r["method"] == "GET"]), 0)

    def test_dry_run_makes_no_network_calls(self) -> None:
        result = owb.run_backup_and_watchdog(
            db_dir=self.db_dir, backup_dir=self.backup_dir,
            azure_sas_url=f"{self.base_url}/ym-backups?sig=dummy", honeybadger_url=f"{self.base_url}/hb/abc", dry_run=True,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(len(self.mock_http.requests), 0)


if __name__ == "__main__":
    unittest.main()
