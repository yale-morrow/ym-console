"""Verified SQLite hot backups with 14-day retention."""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import shutil
import sqlite3
import tempfile

DATA_DIR = Path("/var/lib/trading-paper")


def copy_verified_sqlite(src, dst):
    """Copy to a private staging path. Never initialize a vanished or empty source."""
    uri = src.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as source:
        if source.execute("PRAGMA page_count").fetchone()[0] == 0:
            raise sqlite3.DatabaseError(f"Uninitialized SQLite source: {src.name}")
        with closing(sqlite3.connect(dst, timeout=30)) as target:
            source.backup(target, pages=100)
            if target.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise sqlite3.DatabaseError(f"SQLite backup integrity check failed for {src.name}")


def backup_daily(data_dir=DATA_DIR):
    sources = sorted(data_dir.glob("*.sqlite"))
    if not sources:
        raise FileNotFoundError("No SQLite sources found. Previous backups retained.")
    backup_root = data_dir / "backups"
    backup_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    today = datetime.now(timezone.utc).date()
    dest_dir = backup_root / today.isoformat()
    dest_dir.mkdir(mode=0o700, exist_ok=True)

    # Verify every source before replacing any previous same-day snapshot.
    with tempfile.TemporaryDirectory(dir=dest_dir) as staging:
        staged = []
        for src in sources:
            dst = Path(staging) / src.name
            copy_verified_sqlite(src, dst)
            dst.chmod(0o600)
            staged.append(dst)
        for dst in staged:
            dst.replace(dest_dir / dst.name)

    cutoff = today - timedelta(days=14)
    for old in backup_root.iterdir():
        if not old.is_dir() or old.is_symlink():
            continue
        try:
            backup_date = date.fromisoformat(old.name)
        except ValueError:
            continue
        if old.name == backup_date.isoformat() and backup_date < cutoff:
            shutil.rmtree(old)
    return dest_dir


if __name__ == "__main__":
    print("BACKUP_OK", backup_daily())
