"""Daily copy of the SQLite database into BACKUP_DIR (owner-readable only), last 14 kept."""
import datetime
import os
import sqlite3

from django.conf import settings
from django.db import connection

KEEP = 14
EVERY_DAYS = 1


def backups():
    d = settings.BACKUP_DIR
    return sorted(d.glob("db-*.sqlite3")) if d.exists() else []


def backup_db(force=False, today=None):
    """Make a backup if there is none for today yet (or `force`). Returns its path, or None."""
    if connection.vendor != "sqlite":
        return None
    today = today or datetime.date.today()
    existing = backups()
    if existing and not force:
        last = datetime.datetime.strptime(existing[-1].stem[3:11], "%Y%m%d").date()
        if (today - last).days < EVERY_DAYS:
            return None
    d = settings.BACKUP_DIR
    d.mkdir(mode=0o700, exist_ok=True)
    target = d / f"db-{today:%Y%m%d}.sqlite3"
    src = sqlite3.connect(str(settings.DATABASES["default"]["NAME"]))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)  # consistent copy even while the site is in use
    finally:
        dst.close()
        src.close()
    os.chmod(target, 0o600)
    for old in backups()[:-KEEP]:
        old.unlink()
    return target
