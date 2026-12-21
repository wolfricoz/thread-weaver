"""Setting permissions on many channels at once (section 14, runbook item 14-4, premium).

Which channels: start from the picked channels and categories (a category means itself and everything in it), or from
the whole server if none are picked. A type and a name pattern narrow that down. Nothing picked at all means no
channels, never all of them.

With a type or name filter, a category itself is only included when the type "categories" is picked: Discord passes a
category's change on to its synced channels, so it would reach channels the filter left out.
"""
from collections.abc import Iterable
from dataclasses import dataclass, field

import discord

from classes.automation.Triggers import Trigger
from classes.kernel.AccessControl import AccessControl
from classes.permissions import Overrides
from classes.permissions.Overrides import Override, Target, with_inside
from classes.permissions.Writer import Change, change

CATEGORIES = "category"
TYPES: dict[str, tuple[str, type]] = {
	"text"     : ("Text and announcement channels", discord.TextChannel),
	"forum"    : ("Forums and media channels", discord.ForumChannel),
	"voice"    : ("Voice channels", discord.VoiceChannel),
	"stage"    : ("Stage channels", discord.StageChannel),
	CATEGORIES : ("Categories themselves", discord.CategoryChannel),
}


def premium_problem(guild_id: int) -> str | None :
	"""Asked when the panel opens, and again before the change is made."""
	if AccessControl().is_premium(guild_id) :
		return None
	return ("Setting permissions on many channels at once is a premium feature. `/permissions copy` and "
	        "`/permissions template` work on every server.")


@dataclass
class ChannelPick :
	"""How the channels are picked: a list of channels and categories, types, and a name pattern."""
	channel_ids: set[int] = field(default_factory=set)
	types: set[str] = field(default_factory=set)
	name: Trigger | None = None

	def find(self, guild: discord.Guild) -> list[discord.abc.GuildChannel] :
		if not (self.channel_ids or self.types or self.name) :
			return []
		picked = [channel for channel in map(guild.get_channel, sorted(self.channel_ids)) if channel]
		found = with_inside(picked if self.channel_ids else guild.channels, inside=True)
		filtered = bool(self.types or self.name)
		return [channel for channel in found if self._matches(channel, filtered)]

	def _matches(self, channel: discord.abc.GuildChannel, filtered: bool) -> bool :
		if self.types and not any(isinstance(channel, TYPES[name][1]) for name in self.types) :
			return False
		if filtered and isinstance(channel, discord.CategoryChannel) and CATEGORIES not in self.types :
			return False
		return self.name is None or self.name.matches_text(channel.name)


@dataclass
class States :
	"""Permissions to allow, deny and make neutral; each is in at most one of them."""
	allow: int = 0
	deny: int = 0
	neutral: int = 0

	def set(self, name: str | None, permissions: int) -> None :
		"""Moves the permissions to "allow", "deny" or "neutral"; None takes them out, so they aren't changed."""
		for each in ("allow", "deny", "neutral") :
			setattr(self, each, getattr(self, each) & ~permissions | (permissions if each == name else 0))

	def __bool__(self) -> bool :
		return bool(self.allow or self.deny or self.neutral)


def changes(channels: Iterable[discord.abc.GuildChannel], targets: Iterable[Target], states: States) -> list[Change] :
	"""Sets the permissions for each role or member in each channel. Their other permissions stay."""
	targets, planned = list(targets), []
	for channel in channels :
		current = Overrides.read(channel)
		planned += [change(channel, target, current.get(target, Override()).merge(states.allow, states.deny, states.neutral))
		            for target in targets]
	return planned
