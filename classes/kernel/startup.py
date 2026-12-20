"""Start-up settings and the once-per-start guard used by main.py.

Kept out of main.py so they can be tested: importing main.py builds the database and starts the bot.
"""
import os

# Like the sister bots: 5 shards in production, 1 while debugging.
SHARD_COUNT = 5
DEBUG_SHARD_COUNT = 1

_started = False


def shard_count(debug: str | None = None) -> int :
	"""The number of shards to run. `debug` defaults to the DEBUG environment variable."""
	if debug is None :
		debug = os.getenv("DEBUG", "FALSE")
	return DEBUG_SHARD_COUNT if str(debug).strip().upper() == "TRUE" else SHARD_COUNT


def first_ready() -> bool :
	"""True the first time it is called in this process, then False.

	discord.py calls on_ready again after a reconnect; start-up work (the command sync, the start-up notice)
	should run once per start.
	"""
	global _started
	if _started :
		return False
	_started = True
	return True
