"""Channel permission overrides as plain numbers (runbook item 14-1).

Overrides are read and written as Discord's own allow and deny numbers, not through discord.PermissionOverwrite: that
class drops every permission this discord.py version doesn't know yet, so writing back what it read would silently
remove them.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple

import discord

ROLE, MEMBER = 0, 1  # Discord's override types


class Target(NamedTuple) :
	"""Who an override is for: a role (@everyone is the role with the server's id) or a member."""
	kind: int
	id: int

	@classmethod
	def of(cls, target: "discord.Role | discord.abc.User | discord.Object | Target") -> "Target" :
		if isinstance(target, Target) :
			return target
		is_role = isinstance(target, discord.Role) or getattr(target, "type", None) is discord.Role
		return cls(ROLE if is_role else MEMBER, target.id)


@dataclass(frozen=True)
class Override :
	"""What one role or member is allowed and denied in a channel; anything else is neutral."""
	allow: int = 0
	deny: int = 0

	@classmethod
	def of(cls, overwrite: discord.PermissionOverwrite) -> "Override" :
		allow, deny = overwrite.pair()
		return cls(allow.value, deny.value)

	def __bool__(self) -> bool :
		"""False if everything is neutral: Discord then has no override at all."""
		return bool(self.allow or self.deny)

	def merge(self, allow: int = 0, deny: int = 0, neutral: int = 0) -> "Override" :
		"""This override with those permissions set, and the rest as it was."""
		if allow & deny or allow & neutral or deny & neutral :
			raise ValueError("A permission can only be allowed, denied or neutral")
		touched = allow | deny | neutral
		return Override(self.allow & ~touched | allow, self.deny & ~touched | deny)

	def changed(self, other: "Override") -> int :
		"""The permissions that differ between the two."""
		return (self.allow ^ other.allow) | (self.deny ^ other.deny)


ChannelOverrides = dict[Target, Override]


def bits(*names: str) -> int :
	"""discord.py permission names as one number: bits("view_channel", "connect")."""
	return discord.Permissions(**{name : True for name in names}).value


def names_of(value: int) -> list[str] :
	"""The permissions in a number, as discord.py names. One discord.py doesn't know is called "permission_51"."""
	# discord.py calls View Channel "read_messages" here; the rest of the bot says "view_channel".
	names = ["view_channel" if name == "read_messages" else name for name, held in discord.Permissions(value) if held]
	unknown = value & ~bits(*names)
	return names + [f"permission_{bit}" for bit in range(unknown.bit_length()) if unknown >> bit & 1]


def read(channel: discord.abc.GuildChannel) -> ChannelOverrides :
	"""The channel's overrides from the bot's cache."""
	return {Target(o.type, o.id) : Override(o.allow, o.deny) for o in channel._overwrites}


def payload(overrides: ChannelOverrides) -> list[dict] :
	"""Overrides in the shape Discord takes and returns them."""
	return [{"id" : str(target.id), "type" : target.kind, "allow" : str(override.allow), "deny" : str(override.deny)}
	        for target, override in overrides.items() if override]


def followers(category: discord.CategoryChannel) -> list[discord.abc.GuildChannel] :
	"""The category's synced channels. Discord changes these along with the category."""
	own = read(category)
	return [channel for channel in category.channels if read(channel) == own]


def with_inside(channels: Iterable[discord.abc.GuildChannel], inside: bool) -> list[discord.abc.GuildChannel] :
	"""The channels, each once, and with `inside` also every channel in the categories among them."""
	found = {}
	for channel in channels :
		found[channel.id] = channel
		if inside and isinstance(channel, discord.CategoryChannel) :
			found |= {child.id : child for child in channel.channels}
	return list(found.values())


def held_with(member: discord.Member, overrides: ChannelOverrides) -> int :
	"""The member's permissions in a channel with these overrides, the way Discord works them out."""
	held = member.guild_permissions
	if held.administrator :
		return ~0
	everyone = overrides.get(Target(ROLE, member.guild.id), Override())
	value = held.value & ~everyone.deny | everyone.allow
	roles = [overrides[key] for role in member.roles if not role.is_default()
	         and (key := Target(ROLE, role.id)) in overrides]
	value = value & ~_union(o.deny for o in roles) | _union(o.allow for o in roles)
	own = overrides.get(Target(MEMBER, member.id), Override())
	return value & ~own.deny | own.allow


def allowed_by_override(member: discord.Member, overrides: ChannelOverrides, permission: int) -> bool :
	"""True if an override for the member or one of their own roles (not @everyone) allows the permission."""
	keys = [Target(MEMBER, member.id)] + [Target(ROLE, role.id) for role in member.roles if not role.is_default()]
	return any(overrides.get(key, Override()).allow & permission for key in keys)


def _union(values: Iterable[int]) -> int :
	total = 0
	for value in values :
		total |= value
	return total
