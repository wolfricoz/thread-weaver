"""Saves a copy of the database before an update: `python -m scripts.backup`. update.sh runs it.

The copy goes to the `backups` folder, or to BACKUP_DIR, and only the newest three stay: they hold everything the bot
knows about servers and members. Put one back with pg_restore, into an empty database:

	pg_restore --no-owner -d <database> backups/<file>.dump
"""
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from database.database import engine

KEEP = 3
PREFIX = "forummanager-"


def backup(folder: Path) -> Path :
	"""Makes a copy and removes the oldest ones. An unfinished copy never counts as one."""
	url = engine.url
	if url.get_backend_name() != "postgresql" :
		raise RuntimeError(f"Only PostgreSQL can be backed up, and DB_TYPE is {url.get_backend_name()}")
	folder.mkdir(mode=0o700, parents=True, exist_ok=True)
	made = folder / f"{PREFIX}{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.dump"
	unfinished = made.with_suffix(".part")
	# The password goes through the environment: other users of the computer can see a command's arguments.
	command = ["pg_dump", "--format=custom", f"--host={url.host}", f"--port={url.port or 5432}", f"--username={url.username}",
	           f"--file={unfinished}", url.database]
	try :
		os.close(os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
		subprocess.run(command, env=os.environ | {"PGPASSWORD" : url.password or ""}, check=True)
		if not unfinished.stat().st_size :
			raise RuntimeError("pg_dump made an empty file")
		unfinished.replace(made)
	finally :
		unfinished.unlink(missing_ok=True)
	for old in sorted(folder.glob(f"{PREFIX}*.dump"))[:-KEEP] :
		old.unlink()
	return made


def main() -> int :
	try :
		made = backup(Path(os.getenv("BACKUP_DIR") or "backups"))
	except FileNotFoundError :
		print("pg_dump isn't installed. Install the PostgreSQL client, in the same version as the server or newer.")
		return 1
	except (OSError, RuntimeError, subprocess.CalledProcessError) as e :
		print(f"No backup was made: {e}")
		return 1
	print(f"Saved {made} ({made.stat().st_size / 1_000_000:.1f} MB)")
	return 0


if __name__ == "__main__" :
	sys.exit(main())
