"""Who may change which channel permissions with the /permissions commands (runbook item 14-7).

- `may_use()`: Administrators, and staff groups the owner gave the scope "permissions.change".
- `refusal()`: may this person make this change? They need the scope in every channel it touches, and nobody can hand
  out a permission they don't have in that channel themselves: otherwise a staff group with the scope could give
  itself everything the bot has. The writer checks what the bot may do, not the person, so ask this before the preview
  and again on confirm.

Handing out is allowing a permission, but also lifting a deny: that gives it back to whoever has it from elsewhere.
"""
import discord

from classes.kernel.Modules import SAFETY, is_enabled
from classes.kernel.StaffScopes import CHANGE_PERMISSIONS, has_scope
from classes.permissions import Overrides
from classes.permissions.Overrides import Target
from classes.permissions.Writer import Change, PermissionWriter
from classes.support.PermissionNotice import humanize_permission

VIEW = Overrides.bits("view_channel")
SHOWN = 5


def may_use(interaction: discord.Interaction) -> bool :
	"""Whether the person may use the permission tools here, now: for buttons and menus."""
	return (interaction.guild is not None and is_enabled(interaction.guild.id, SAFETY)
	        and has_scope(interaction.user, CHANGE_PERMISSIONS, interaction.channel))


def held_in(member: discord.Member, channel: discord.abc.GuildChannel) -> int :
	"""The permissions the member has in the channel. The owner and Administrators have all of them."""
	held = Overrides.held_with(member, Overrides.read(channel))
	return held if held & VIEW else 0  # who can't see a channel has nothing there


def given(item: Change) -> int :
	"""The permissions a change hands out."""
	return (item.after.allow & ~item.before.allow) | (item.before.deny & ~item.after.deny)


def outside(member: discord.Member, channels) -> str | None :
	"""Refuses channels where the member's staff group doesn't work."""
	closed = {channel.id : channel for channel in channels if not has_scope(member, CHANGE_PERMISSIONS, channel)}
	if not closed :
		return None
	return f"You can't change permissions in {_some([channel.mention for channel in closed.values()])}."


def refusal(member: discord.Member, writer: PermissionWriter) -> str | None :
	"""Why this member may not make this change, or None."""
	if why := outside(member, writer.channels + writer.followers()) :
		return why
	lacking: dict[int, str] = {}  # channel id: what's missing there
	for channel in writer.channels :
		missing = _handed_out(writer, channel) & ~held_in(member, channel)
		if missing :
			names = ", ".join(humanize_permission(name) for name in Overrides.names_of(missing))
			lacking[channel.id] = f"- {channel.mention}: {names}"
	if not lacking :
		return None
	lines = list(lacking.values())
	more = [f"- … and {len(lines) - SHOWN} more channels"] if len(lines) > SHOWN else []
	return "\n".join(["You can't hand out permissions you don't have in the channel yourself. An Administrator can. "
	                  "Nothing was changed.", *lines[:SHOWN], *more])


def _handed_out(writer: PermissionWriter, channel: discord.abc.GuildChannel) -> int :
	"""What the change hands out in one channel. What the bot already has there and keeps isn't handed out."""
	bot = Target.of(writer.guild.me)
	total = 0
	for target, item in writer.plan[channel.id].items() :
		kept = Overrides.held_with(writer.guild.me, Overrides.read(channel)) if target == bot else 0
		total |= given(item) & ~kept
	return total


def _some(names: list[str]) -> str :
	return ", ".join(names[:SHOWN]) + (f" and {len(names) - SHOWN} more" if len(names) > SHOWN else "")
