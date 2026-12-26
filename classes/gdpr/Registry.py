"""Who stores what about members: every feature that stores member data registers it here once.

/gdpr data and /gdpr removal (modules/Gdpr.py) work with what is registered and know nothing about the features. To add
yours, put a block in classes/gdpr/Sources.py:

	def _notes(user_id) :
		return [Record(f"Note of {day(row.created_at)}", row.server_id) for row in ...]

	def _erase_notes(user_id) :
		return GdprTransactions().apply(delete(Notes).where(Notes.member_id == user_id))

	register("Notes", _notes, _erase_notes, tables=("notes",), on_removal="They are deleted.")

- `export(user_id)` returns a Record for everything stored about this member and nobody else. Match IDs exactly (never
  LIKE alone), and leave out who else was involved: that is the other person's data.
- `erase(user_id)` erases it and raises if that fails, so the bot tries again the next day. GdprTransactions().apply()
  does. It can run twice.
- Not erasing? Pass None and say why in `on_removal`; the member reads it.
- Do servers have to be warned first, and can they keep some of it? Pass a WarnFirst as `warn_first`. These sources are erased
  last, and only if the others worked, so that the member is told once what happened.
- `on_removal` is what the member is told happens to it, in a full sentence.

tests/test_modules/test_gdpr_export.py fails when a table with a member ID in it isn't registered.
"""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime

import discord


@dataclass(frozen=True)
class Record :
	"""One thing stored about the member. `kept` if a removal leaves this one alone."""
	text: str
	server_id: int | None = None
	kept: bool = False


@dataclass(frozen=True)
class WarnFirst :
	"""What a source does around a removal, for data that servers may have a reason to keep."""
	# A request runs until this moment: (bot, user ID, moment). Can be called again for the same request.
	asked: Callable[[discord.Client, int, datetime], Awaitable[None]]
	# It was cancelled: (bot, user ID) -> the servers that asked() told, which have to hear this as well.
	cancelled: Callable[[discord.Client, int], Awaitable[list[discord.Guild]]]
	# What erase() is about to do, for the member; None if there's nothing to say.
	summary: Callable[[int], str | None]
	# Sends the member that text, once everything is erased.
	tell: Callable[[discord.Client, int, str], Awaitable[None]]


@dataclass(frozen=True)
class Source :
	"""A kind of member data: how to show it and how to erase it."""
	title: str
	export: Callable[[int], list[Record]]
	erase: Callable[[int], int] | None
	tables: tuple[str, ...]
	on_removal: str
	warn_first: WarnFirst | None = None


@dataclass(frozen=True)
class Section :
	"""What one source has about a member. `failed`: it couldn't be read, so it isn't known."""
	source: Source
	records: list[Record] = field(default_factory=list)
	failed: bool = False

	@property
	def erasable(self) -> list[Record] :
		return [record for record in self.records if not record.kept] if self.source.erase else []

	@property
	def to_erase(self) -> bool :
		"""Whether a removal has work to do here. A source that couldn't be read may have something."""
		return bool(self.erasable) or (self.failed and self.source.erase is not None)


_sources: dict[str, Source] = {}


def register(title: str, export: Callable[[int], list[Record]], erase: Callable[[int], int] | None, *,
             tables: tuple[str, ...], on_removal: str, warn_first: WarnFirst | None = None) -> None :
	"""Registers a kind of member data. The same title again replaces it."""
	_sources[title] = Source(title, export, erase, tables, on_removal, warn_first)


def sources() -> list[Source] :
	return list(_sources.values())


def warn_first() -> list[WarnFirst] :
	return [source.warn_first for source in sources() if source.warn_first]


def collect(user_id: int) -> list[Section] :
	"""Everything stored about the member. A source that fails is marked, so nothing goes missing silently."""
	sections = []
	for source in sources() :
		try :
			sections.append(Section(source, source.export(user_id)))
		except Exception as e :
			logging.error(f"GDPR: could not read {source.title}: {e}", exc_info=True)
			sections.append(Section(source, failed=True))
	return sections


def erase(user_id: int) -> list[str] :
	"""Erases everything that can be erased. Returns the titles that failed; the others are done."""
	failed = []
	for source in sorted(sources(), key=lambda source : source.warn_first is not None) :
		if source.erase is None :
			continue
		if source.warn_first and failed :
			failed.append(source.title)
			continue
		try :
			source.erase(user_id)
		except Exception as e :
			logging.error(f"GDPR: could not erase {source.title}: {e}", exc_info=True)
			failed.append(source.title)
	return failed
