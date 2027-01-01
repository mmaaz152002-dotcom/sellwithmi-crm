"""Backup the CRM database. Usage: python scripts/backup.py [output_dir]
Postgres (DATABASE_URL=postgresql...): uses pg_dump if available.
SQLite: consistent online copy via sqlite3 backup API.
Schedule daily (cron / Task Scheduler) and copy backups off-server.
"""
import os, sqlite3, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "backups"); out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    url = os.environ.get("DATABASE_URL", "sqlite:///./agency_crm.db")
    if url.startswith("postgresql"):
        dest = out / f"crm-{stamp}.dump"
        pg_url = url.replace("postgresql+psycopg://", "postgresql://")
        r = subprocess.run(["pg_dump", "--format=custom", "--file", str(dest), pg_url])
        if r.returncode != 0: sys.exit("pg_dump failed - is postgresql-client installed / DATABASE_URL correct?")
    else:
        src_path = url.replace("sqlite:///", "")
        dest = out / f"crm-{stamp}.db"
        src = sqlite3.connect(src_path); dst = sqlite3.connect(str(dest))
        with dst: src.backup(dst)
        src.close(); dst.close()
    print(f"Backup written: {dest} ({dest.stat().st_size} bytes)")
    print("Restore: see DEPLOYMENT.md > Backups & restore. Test restores regularly.")

if __name__ == "__main__":
    main()
