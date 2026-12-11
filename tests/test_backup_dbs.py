"""Regression tests for verified daily SQLite backup and retention."""

from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

from backup_dbs import backup_daily


def _seed(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE ledger (amount INTEGER)")
        db.execute("INSERT INTO ledger VALUES (123)")


class TestBackupRetention(unittest.TestCase):
    def test_prunes_only_dated_backup_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            _seed(data_dir / "paper.sqlite")
            backup_root = data_dir / "backups"
            expired = backup_root / (date.today() - timedelta(days=20)).isoformat()
            recent = backup_root / (date.today() - timedelta(days=2)).isoformat()
            unrelated = backup_root / "0-manual"
            invalid_date = backup_root / "1999-02-30"
            for directory in (expired, recent, unrelated, invalid_date):
                directory.mkdir(parents=True)

            backup_daily(data_dir)

            self.assertFalse(expired.exists())
            self.assertTrue(recent.is_dir())
            self.assertTrue(unrelated.is_dir())
            self.assertTrue(invalid_date.is_dir())

    def test_no_sources_preserves_last_good_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            previous = root / "backups" / "2020-01-01"
            previous.mkdir(parents=True)
            _seed(previous / "paper.sqlite")
            with self.assertRaises(FileNotFoundError):
                backup_daily(root)
            self.assertTrue((previous / "paper.sqlite").exists())

    def test_restorable_snapshot_survives_invalid_rerun(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "paper#1.sqlite"
            _seed(src)
            backup_daily(root)
            dst = next((root / "backups").glob("*/paper#1.sqlite"))
            original = dst.read_bytes()
            with closing(sqlite3.connect(dst)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                self.assertEqual(db.execute("SELECT amount FROM ledger").fetchone(), (123,))
            src.write_bytes(b"")
            with self.assertRaises(sqlite3.DatabaseError):
                backup_daily(root)
            self.assertEqual(dst.read_bytes(), original)
            self.assertEqual(list(dst.parent.iterdir()), [dst])

    def test_stages_all_databases_and_copies_only_committed_wal_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "console.sqlite"
            _seed(src)
            with closing(sqlite3.connect(src)) as writer:
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("INSERT INTO ledger VALUES (456)")
                writer.commit()
                writer.execute("INSERT INTO ledger VALUES (789)")
                snapshot = backup_daily(root) / src.name
                writer.commit()
                (root / "paper.sqlite").write_bytes(b"corrupt")
                with self.assertRaises(sqlite3.DatabaseError):
                    backup_daily(root)
            with closing(sqlite3.connect(snapshot)) as db:
                self.assertEqual(db.execute("SELECT amount FROM ledger ORDER BY amount").fetchall(),
                                 [(123,), (456,)])
