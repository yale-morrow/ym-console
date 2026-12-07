"""Online SQLite hot backup with 14-day retention."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import sqlite3

DATA_DIR = Path("/var/lib/trading-paper")
BACKUP_ROOT = DATA_DIR / "backups"
BACKUP_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
dest_dir = BACKUP_ROOT / today
dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

for db_file in sorted(DATA_DIR.glob("*.sqlite")):
    dst = dest_dir / db_file.name
    with sqlite3.connect(db_file) as src_conn, sqlite3.connect(dst) as dst_conn:
        src_conn.backup(dst_conn)
    dst.chmod(0o600)

cutoff = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
for old in BACKUP_ROOT.iterdir():
    if old.is_dir() and old.name < cutoff:
        shutil.rmtree(old, ignore_errors=True)
print("BACKUP_OK", dest_dir)
