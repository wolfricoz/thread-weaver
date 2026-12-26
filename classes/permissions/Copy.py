"""Copying permissions between channels, and syncing channels to their category (section 14, runbook item 14-3).

Merge, the default, adds what the source allows and denies to the target. It never takes access away that the target
gives: where the source denies something that the same role or member is allowed in the target, the target keeps it.
`Copied.kept` counts those, so the preview can say so. Overrides the source doesn't have stay as they are.

Replace makes the target's overrides exactly the source's.

Either can be limited to one role or member with `only`.
"""
from collections.abc import Iterable
from dataclasses import dataclass, field

import discord

from classes.permissions import Overrides
from classes.permissions.Overrides import Override, Target
from classes.permissions.Writer import Change, change, changes_to_match


@dataclass
class Copied :
	"""The planned changes, and how many permissions a merge left allowed although the source denies them."""
	changes: list[Change] = field(default_factory=list)
	kept: int = 0


def copy(source: discord.abc.GuildChannel, targets: Iterable[discord.abc.GuildChannel], replace: bool = False,
         only: Target | None = None) -> Copied :
	wanted = {target : override for target, override in Overrides.read(source).items()
	          if override and only in (None, target)}
	result = Copied()
	for channel in targets :
		if channel.id == source.id :
			continue
		if replace :
			result.changes += [item for item in changes_to_match(channel, wanted) if only in (None, item.target)]
			continue
		current = Overrides.read(channel)
		for target, override in wanted.items() :
			before = current.get(target, Override())
			conflict = override.deny & before.allow
			result.kept += conflict.bit_count()
			result.changes.append(change(channel, target, before.merge(allow=override.allow, deny=override.deny & ~conflict)))
	return result


def sync(channels: Iterable[discord.abc.GuildChannel]) -> list[Change] :
	"""Makes each channel's overrides those of its category. Channels without a category are left out."""
	return [item for channel in channels if channel.category
	        for item in changes_to_match(channel, Overrides.read(channel.category))]
