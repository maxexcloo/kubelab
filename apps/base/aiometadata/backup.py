import sqlite3
import subprocess
from contextlib import closing
from os import environ
from pathlib import Path

source_database = "file:/sources/data/db.sqlite?mode=ro"
snapshot = Path("/snapshot/data/db.sqlite")
snapshot.parent.mkdir()
with (
    closing(sqlite3.connect(source_database, uri=True)) as source,
    closing(sqlite3.connect(snapshot)) as destination,
):
    source.backup(destination, pages=256)

restic = "/tools/restic"
if subprocess.run(
    [restic, "cat", "config"],
    check=False,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
).returncode:
    subprocess.run([restic, "init"], check=True)
subprocess.run(
    [
        restic,
        "backup",
        "--host",
        environ["BACKUP_HOST"],
        "--tag",
        "app-state",
        "/snapshot",
    ],
    check=True,
)
subprocess.run([restic, "forget", "--keep-within", "14d", "--prune"], check=True)
