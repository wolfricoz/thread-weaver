"""Saves a copy of the database before an update: `python -m scripts.backup`. update.sh runs it.

The copy goes to the `backups` folder next to the bot, or to BACKUP_DIR. They hold everything the bot knows about servers
and members, so only the newest three stay, and none longer than KEEP_DAYS: the bot looks every day
(classes/support/RetentionPolicy.py), because without updates nothing else would remove them. Put one back with pg_restore, into an empty database:

	pg_restore --no-owner -d <database> backups/<file>.dump
"""
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from database.database import engine

KEEP = 3
KEEP_DAYS = 30
PREFIX = "forummanager-"
MADE = "%Y%m%d-%H%M%S"
ROOT = Path(__file__).resolve().parent.parent


def backup_folder() -> Path :
	"""Where the copies are. The same folder for update.sh and the bot, wherever either was started."""
	return ROOT / (os.getenv("BACKUP_DIR") or "backups")


def remove_older_than(days: int, folder: Path | None = None) -> int :
	"""Deletes copies made more than `days` days ago, by the date in their name. Other files stay. Returns how many went."""
	limit, removed = datetime.now(timezone.utc) - timedelta(days=days), 0
	for path in (folder or backup_folder()).glob(f"{PREFIX}*") :
		try :
			made = datetime.strptime(path.stem.removeprefix(PREFIX), MADE).replace(tzinfo=timezone.utc)
		except ValueError :
			continue
		if path.suffix in (".dump", ".part") and made < limit :
			path.unlink(missing_ok=True)
			removed += 1
	return removed


def backup(folder: Path) -> Path :
	"""Makes a copy and removes the oldest ones. An unfinished copy never counts as one."""
	url = engine.url
	if url.get_backend_name() != "postgresql" :
		raise RuntimeError(f"Only PostgreSQL can be backed up, and DB_TYPE is {url.get_backend_name()}")
	folder.mkdir(mode=0o700, parents=True, exist_ok=True)
	made = folder / f"{PREFIX}{datetime.now(timezone.utc).strftime(MADE)}.dump"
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
	remove_older_than(KEEP_DAYS, folder)
	return made


def main() -> int :
	try :
		made = backup(backup_folder())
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
