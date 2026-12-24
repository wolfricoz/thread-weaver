"""Switches modules on for the servers that were there before the modules (runbook item 99-4).

A module is off until a server switches it on. Without this step an update would silently stop what servers use today:

- Forums: on for every server.
- Automod: on where Forums is on, because the forum checks belong to it. It adds no rules.
- Logging: on where a moderation or bot settings log is set.

`python -m scripts.switchover` shows what it would do, and `--apply` does it; update.sh runs that. A server that
already chose, on or off, keeps its choice. Each module is done once, in the first update that has it, and noted in
DONE_FILE, so servers that join later start with everything off like any new server.
"""
import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel import Modules
from database.database import Config, Servers, SessionLocal

DONE_FILE = Path(".switchover-done")
LOG_KEYS = ("AUTOMOD_LOG", "CHANGES_LOG")
FORUMS_KEY = f"{Modules.KEY_PREFIX}FORUMS"

# In this order: Automod looks at what Forums became. A module this version doesn't have yet is skipped.
WHERE: dict[str, Callable[[dict[str, str]], bool]] = {
	"FORUMS"  : lambda config : True,
	"AUTOMOD" : lambda config : config.get(FORUMS_KEY) == "ENABLED",
	"LOGGING" : lambda config : any(config.get(key) for key in LOG_KEYS),
}


def done(file: Path) -> set[str] :
	return set(file.read_text(encoding="utf-8").split()) if file.exists() else set()


def switch_over(modules: list[str], apply: bool) -> dict[str, list[int]] :
	"""The servers each module is switched on for. All in one transaction, so a failure changes nothing."""
	changed = {name : [] for name in modules}
	with SessionLocal() as session :
		servers: dict[int, dict[str, str]] = {server : {} for server in session.scalars(select(Servers.id).order_by(Servers.id))}
		for guild, key, value in session.execute(select(Config.guild, Config.key, Config.value)) :
			servers[guild][key.upper()] = value
		for name in modules :
			key = f"{Modules.KEY_PREFIX}{name}"
			for server, config in servers.items() :
				if key in config or not WHERE[name](config) :
					continue
				config[key] = "ENABLED"
				changed[name].append(server)
				session.add(Config(guild=server, key=key, value="ENABLED"))
		if apply :
			session.commit()
		else :
			session.rollback()
	return changed


def main(arguments: list[str] | None = None, file: Path = DONE_FILE) -> int :
	parser = argparse.ArgumentParser(description="Switches modules on for servers that were there before the modules.")
	parser.add_argument("--apply", action="store_true", help="make the changes; without this they are only shown")
	apply = parser.parse_args(arguments).apply
	earlier = done(file)
	modules = [name for name in WHERE if name in Modules.REGISTRY and name not in earlier]
	if not modules :
		print("Nothing to switch on: every module was done in an earlier update.")
		return 0
	try :
		changed = switch_over(modules, apply)
	except SQLAlchemyError as e :
		print(f"Nothing was changed: {type(e).__name__}")
		return 1
	for name, servers in changed.items() :
		print(f"{name}: {'switched on' if apply else 'would be switched on'} for {len(servers)} servers")
		if not apply and servers :
			print("  " + ", ".join(map(str, servers)))
	if apply :
		file.write_text("\n".join(sorted(earlier | set(modules))) + "\n", encoding="utf-8")
	return 0


if __name__ == "__main__" :
	sys.exit(main())
