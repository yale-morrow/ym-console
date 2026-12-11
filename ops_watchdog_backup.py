#!/usr/bin/env python3
"""Zero-RAM Cron Watchdog (Honeybadger) + Offsite Azure Blob SQLite Backups.

Refactored with clean Single-Responsibility classes composing `ym_common.HttpClient`.
Pure Python standard library only (zero third-party dependencies).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Any, Iterator, Sequence
import urllib.parse

from ym_common import HttpClient, redact_url_query

CHUNK_SIZE = 64 * 1024
DEFAULT_DB_NAMES = ("console.sqlite", "paper.sqlite")
DEFAULT_RETENTION_DAYS = 14
USER_AGENT = "ym-console-ops-watchdog/1.0"


class HoneybadgerWatchdog:
    """Sends lightweight dead-man's-switch HTTP GET check-ins to Honeybadger."""

    def __init__(self, client: HttpClient | None = None) -> None:
        self.client = client or HttpClient(user_agent=USER_AGENT)

    def ping(self, checkin_url: str, timeout: int = 8, *, dry_run: bool = False) -> dict[str, Any]:
        if not checkin_url or not checkin_url.strip():
            return {"ok": False, "status": None, "dry_run": dry_run, "error": "checkin_url is empty"}

        url = checkin_url.strip()
        if dry_run:
            return {"ok": True, "status": None, "dry_run": True, "url": redact_url_query(url), "error": None}

        res = self.client.get(url, timeout=timeout)
        return {"ok": res.ok, "status": res.status, "dry_run": False, "url": res.url, "error": res.error}


class SqliteHotBackuper:
    """Creates integrity-checked SQLite hot backups, gzip-compressed with SHA-256 sidecars."""

    def __init__(self, chunk_size: int = CHUNK_SIZE) -> None:
        if chunk_size <= 0:
            raise ValueError("Backup chunk size must be positive")
        self.chunk_size = chunk_size

    def _stream_file(self, path: Path) -> Iterator[bytes]:
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(self.chunk_size)
                if not chunk:
                    break
                yield chunk

    def backup(self, src_db_path: str | Path, dest_gz_path: str | Path) -> dict[str, Any]:
        src = Path(src_db_path)
        dest = Path(dest_gz_path)
        if not src.is_file():
            raise FileNotFoundError(f"Source SQLite database not found: {src}")
        sha_sidecar = Path(f"{dest}.sha256")
        if src.resolve() in (dest.resolve(), sha_sidecar.resolve()):
            raise ValueError("Backup outputs must be separate from the source")

        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".tmp_backup_", dir=dest.parent) as staging:
            tmp_sqlite = Path(staging) / "snapshot.sqlite"
            tmp_gz = Path(staging) / "snapshot.sqlite.gz"
            tmp_sha = Path(staging) / "digest.sha256"
            self._copy_and_verify_sqlite(src, tmp_sqlite)
            with gzip.open(tmp_gz, "wb", compresslevel=6) as gz_out:
                for chunk in self._stream_file(tmp_sqlite):
                    gz_out.write(chunk)
            tmp_gz.chmod(0o600)

            digest = hashlib.sha256()
            for chunk in self._stream_file(tmp_gz):
                digest.update(chunk)
            sha256_hex = digest.hexdigest()

            # Finish both files before replacing a previous snapshot.
            tmp_sha.write_text(f"{sha256_hex}  {dest.name}\n", encoding="utf-8")
            os.replace(tmp_gz, dest)
            os.replace(tmp_sha, sha_sidecar)

            return {
                "src": str(src),
                "dest": str(dest),
                "sha256_file": str(sha_sidecar),
                "size_bytes": dest.stat().st_size,
                "sha256": sha256_hex,
                "integrity": "ok",
            }

    @staticmethod
    def _copy_and_verify_sqlite(src: Path, dst: Path) -> None:
        src_conn = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=30.0)
        try:
            if src_conn.execute("PRAGMA page_count").fetchone()[0] == 0:
                raise sqlite3.DatabaseError(f"Uninitialized SQLite source: {src.name}")
            dst_conn = sqlite3.connect(str(dst), timeout=30.0)
            try:
                src_conn.backup(dst_conn, pages=100)
                row = dst_conn.execute("PRAGMA integrity_check;").fetchone()
                integrity = row[0] if row else "unknown"
                if integrity != "ok":
                    raise RuntimeError(f"SQLite backup integrity_check failed for {src.name}: {integrity}")
            finally:
                dst_conn.close()
        finally:
            src_conn.close()

    @staticmethod
    def prune(
        backup_dir: str | Path,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        *,
        now: datetime | None = None,
        dry_run: bool = False,
        db_names: Sequence[str] | None = None,
    ) -> list[str]:
        if retention_days < 1:
            raise ValueError("Retention must be at least one day")
        target_dir = Path(backup_dir)
        if not target_dir.is_dir():
            return []
        managed = None if db_names is None else {name.removesuffix(".sqlite") for name in db_names}
        cutoff_ts = ((now or datetime.now(timezone.utc)) - timedelta(days=retention_days)).timestamp()
        pruned: list[str] = []
        for entry in sorted(target_dir.iterdir()):
            if entry.is_symlink() or not entry.is_file():
                continue
            archive = entry.name.removesuffix(".sha256")
            if not archive.endswith(".sqlite.gz"):
                continue
            stem, _, stamp = archive.removesuffix(".sqlite.gz").rpartition("_")
            if not stem or (managed is not None and stem not in managed):
                continue
            try:
                parsed = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ")
            except ValueError:
                continue
            if parsed.strftime("%Y%m%dT%H%M%SZ") != stamp:
                continue
            if entry.stat().st_mtime < cutoff_ts:
                if not dry_run:
                    entry.unlink()
                pruned.append(str(entry))
        return pruned


class AzureBlobUploader:
    """Uploads files to Azure Blob Storage using a container SAS URL and stdlib PUT."""

    def __init__(self, client: HttpClient | None = None) -> None:
        self.client = client or HttpClient(user_agent=USER_AGENT)

    @staticmethod
    def build_blob_url(container_sas_url: str, blob_name: str) -> str:
        parts = urllib.parse.urlsplit(container_sas_url.strip())
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError("Invalid Azure container SAS URL")
        encoded_blob = urllib.parse.quote(blob_name.lstrip("/"), safe="/")
        full_path = f"{parts.path.rstrip('/')}/{encoded_blob}"
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, full_path, parts.query, ""))

    def upload(
        self,
        file_path: str | Path,
        container_sas_url: str,
        blob_name: str,
        timeout: int = 30,
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        src = Path(file_path)
        if not dry_run and not src.is_file():
            return {"ok": False, "status": None, "blob_name": blob_name, "dry_run": dry_run, "error": f"File not found: {src}"}
        try:
            blob_url = self.build_blob_url(container_sas_url, blob_name)
        except ValueError as exc:
            return {"ok": False, "status": None, "blob_name": blob_name, "dry_run": dry_run, "error": str(exc)}

        safe_url = redact_url_query(blob_url)
        if dry_run:
            return {"ok": True, "status": None, "blob_name": blob_name, "url": safe_url, "dry_run": True, "error": None}

        payload = src.read_bytes()
        headers = {
            "x-ms-blob-type": "BlockBlob",
            "Content-Type": "application/gzip" if src.name.endswith(".gz") else "application/octet-stream",
            "Content-Length": str(len(payload)),
        }
        res = self.client.put(blob_url, payload, headers=headers, timeout=timeout, ok_statuses={200, 201})
        out: dict[str, Any] = {
            "ok": res.ok,
            "status": res.status,
            "blob_name": blob_name,
            "url": res.url,
            "dry_run": False,
            "error": res.error,
        }
        if res.ok:
            out["bytes_uploaded"] = len(payload)
        return out


class BackupWatchdogRunner:
    """Orchestrates SQLite hot backups, retention pruning, Azure offsite upload, and Honeybadger ping."""

    def __init__(
        self,
        backuper: SqliteHotBackuper | None = None,
        uploader: AzureBlobUploader | None = None,
        watchdog: HoneybadgerWatchdog | None = None,
    ) -> None:
        self.backuper = backuper or SqliteHotBackuper()
        self.uploader = uploader or AzureBlobUploader()
        self.watchdog = watchdog or HoneybadgerWatchdog()

    def _process_single_db(
        self, name: str, db_dir: Path, backup_dir: Path, stamp: str,
        sas_url: str | None, *, dry_run: bool, timeout: int,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
        src = db_dir / name
        dest_name = f"{name.removesuffix('.sqlite')}_{stamp}.sqlite.gz"
        dest_path = backup_dir / dest_name
        if dry_run:
            b_info = {"src": str(src), "dest": str(dest_path), "dry_run": True, "exists": src.is_file()}
            if not b_info["exists"]:
                return b_info, None, f"Source SQLite database not found: {name}"
            u_info = self.uploader.upload(dest_path, sas_url, dest_name, timeout=timeout, dry_run=True) if sas_url else None
            err = f"Invalid upload configuration: {u_info['error']}" if u_info and not u_info["ok"] else None
            return b_info, u_info, err
        try:
            b_info = self.backuper.backup(src, dest_path)
            if not sas_url:
                return b_info, None, None
            u_info = self.uploader.upload(dest_path, sas_url, dest_name, timeout=timeout, dry_run=False)
            err = None if u_info["ok"] else f"Upload failed for {dest_name}: {u_info['error']}"
            return b_info, u_info, err
        except Exception as exc:
            return None, None, f"Backup failed for {name}: {exc}"

    def _run_watchdog(self, hb_url: str | None, errors: list[str], *, dry_run: bool, timeout: int) -> dict[str, Any] | None:
        if not hb_url:
            return None
        if errors:
            return {"ok": False, "skipped": True, "reason": "Skipped check-in because earlier backup/upload step failed"}
        res = self.watchdog.ping(hb_url, timeout=min(timeout, 10), dry_run=dry_run)
        if not res["ok"]:
            errors.append(f"Honeybadger ping failed: {res['error']}")
        return res

    def run(
        self,
        db_dir: str | Path | None = None,
        backup_dir: str | Path | None = None,
        db_names: Sequence[str] = DEFAULT_DB_NAMES,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        azure_sas_url: str | None = None,
        honeybadger_url: str | None = None,
        *,
        dry_run: bool = False,
        timeout: int = 30,
    ) -> dict[str, Any]:
        r_db = Path(db_dir if db_dir is not None else os.environ.get("YM_CONSOLE_DB_DIR", "/var/lib/trading-paper"))
        r_bak = Path(backup_dir if backup_dir is not None else os.environ.get("YM_CONSOLE_BACKUP_DIR", "/var/backups/trading-paper"))
        sas = azure_sas_url if azure_sas_url is not None else (os.environ.get("AZURE_BACKUP_SAS_URL", "").strip() or None)
        hb = honeybadger_url if honeybadger_url is not None else (os.environ.get("HONEYBADGER_CHECKIN_URL", "").strip() or None)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backups, uploads, errors = [], [], []
        names = tuple(db_names)
        if not names:
            errors.append("No source databases configured")
        if retention_days < 1:
            errors.append("Retention must be at least one day")
        if not errors:
            for name in names:
                b, u, err = self._process_single_db(name, r_db, r_bak, stamp, sas, dry_run=dry_run, timeout=timeout)
                if b: backups.append(b)
                if u: uploads.append(u)
                if err: errors.append(err)
        pruned = []
        if not errors:
            try:
                pruned = self.backuper.prune(r_bak, retention_days=retention_days, dry_run=dry_run, db_names=names)
            except OSError as exc:
                errors.append(f"Backup retention failed: {exc}")
        wd = self._run_watchdog(hb, errors, dry_run=dry_run, timeout=timeout)
        return {"ok": len(errors) == 0, "timestamp_utc": stamp, "dry_run": dry_run, "backups": backups, "uploads": uploads, "pruned_count": len(pruned), "pruned_files": pruned, "watchdog": wd, "errors": errors}


# Backward-compatible module-level facades
def ping_honeybadger(checkin_url: str, timeout: int = 8, *, dry_run: bool = False) -> dict[str, Any]:
    return HoneybadgerWatchdog().ping(checkin_url, timeout=timeout, dry_run=dry_run)


def create_sqlite_hot_backup(src_db_path: str | Path, dest_gz_path: str | Path) -> dict[str, Any]:
    return SqliteHotBackuper().backup(src_db_path, dest_gz_path)


def upload_to_azure_blob_sas(
    file_path: str | Path, container_sas_url: str, blob_name: str, timeout: int = 30, *, dry_run: bool = False
) -> dict[str, Any]:
    return AzureBlobUploader().upload(file_path, container_sas_url, blob_name, timeout=timeout, dry_run=dry_run)


def prune_old_backups(
    backup_dir: str | Path, retention_days: int = DEFAULT_RETENTION_DAYS, *, now: datetime | None = None, dry_run: bool = False
) -> list[str]:
    return SqliteHotBackuper.prune(backup_dir, retention_days=retention_days, now=now, dry_run=dry_run)


def run_backup_and_watchdog(**kwargs: Any) -> dict[str, Any]:
    return BackupWatchdogRunner().run(**kwargs)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-dependency SQLite hot backup + Azure Blob upload + Honeybadger watchdog.")
    parser.add_argument("--db-dir", default=None)
    parser.add_argument("--backup-dir", default=None)
    parser.add_argument("--retention-days", type=int, default=DEFAULT_RETENTION_DAYS)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    result = BackupWatchdogRunner().run(
        db_dir=args.db_dir, backup_dir=args.backup_dir, retention_days=args.retention_days, dry_run=args.dry_run
    )
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
