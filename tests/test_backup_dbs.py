"""Regression tests for SQLite backup retention."""

from datetime import date, timedelta
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


class TestBackupRetention(unittest.TestCase):
    def test_prunes_only_dated_backup_directories(self):
        script = Path(__file__).resolve().parents[1] / "backup_dbs.py"
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            backup_root = data_dir / "backups"
            expired = backup_root / (date.today() - timedelta(days=20)).isoformat()
            recent = backup_root / (date.today() - timedelta(days=2)).isoformat()
            unrelated = backup_root / "0-manual"
            invalid_date = backup_root / "1999-02-30"
            for directory in (expired, recent, unrelated, invalid_date):
                directory.mkdir(parents=True)

            with patch("pathlib.Path", return_value=data_dir):
                runpy.run_path(str(script), run_name="__main__")

            self.assertFalse(expired.exists())
            self.assertTrue(recent.is_dir())
            self.assertTrue(unrelated.is_dir())
            self.assertTrue(invalid_date.is_dir())
