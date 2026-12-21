"""The screens of /userinfo, /serverinfo, /avatar and /roleinfo (section 13, runbook item 13-5).

Everything comes from the bot's cache, without asking Discord. The cache can miss things: a member who left, roles or
an owner that weren't loaded, a server whose members are still coming in. What isn't known is left out, or said to be
at least that much.

Names and descriptions are written by members: escape them with plain(), and send with AllowedMentions.none().
"""
import discord
from discord.utils import escape_markdown, escape_mentions, format_dt

from classes.permissions.Dangerous import dangerous_in
from classes.support.PermissionNotice import humanize_permission

# The most roles /userinfo lists. Discord allows 4,000 characters on one screen, and the staff block needs room too.
MAX_ROLES = 30
MAX_DESCRIPTION = 300
AVATAR_SIZE = 1024
# Worth a mention next to the dangerous ones (classes/permissions/Dangerous.py).
NOTABLE_PERMISSIONS = ("manage_messages", "manage_threads", "manage_nicknames", "manage_expressions", "manage_events",
                       "view_audit_log", "mute_members", "deafen_members", "move_members")


def plain(text: str) -> str :
	"""A name or description as typed: no formatting, no masked links, no mentions, on one line."""
	return escape_mentions(escape_markdown(" ".join(text.split())))


def when(moment) -> str :
	return f"{format_dt(moment, 'D')} ({format_dt(moment, 'R')})" if moment else "unknown"


def listed(names: list[str], limit: int) -> str :
	more = f" and {len(names) - limit} more" if len(names) > limit else ""
	return ", ".join(names[:limit]) + more


def lines(*rows: tuple[str, object]) -> str :
	"""One line per detail. Rows without a value are left out."""
	return "\n".join(f"**{label}:** {value}" for label, value in rows if value not in (None, ""))


class InfoLayout(discord.ui.LayoutView) :
	"""A title and details in a box, with a picture next to them if there is one."""

	def __init__(self, title: str, details: str, picture: str | None = None, colour: discord.Colour | None = None) :
		super().__init__(timeout=None)
		text = discord.ui.TextDisplay(f"## {title}\n{details}")
		self.container = discord.ui.Container(accent_colour=colour if colour is not None and colour.value else None)
		# A section can't be without its picture.
		self.container.add_item(discord.ui.Section(text, accessory=discord.ui.Thumbnail(picture)) if picture else text)
		self.add_item(self.container)

	def add_block(self, *items: discord.ui.Item) -> None :
		"""Adds a part under the details, after a line."""
		self.container.add_item(discord.ui.Separator())
		for item in items :
			self.container.add_item(item)


def user_info(user: discord.Member | discord.User, staff_block: list[discord.ui.Item] | None = None) -> InfoLayout :
	"""A member, or a user who isn't in the server. `staff_block` comes last; whoever passes it has checked that the
	person looking is staff."""
	member = user if isinstance(user, discord.Member) else None
	roles, colour = [], None
	if member is not None :
		roles = [role.mention for role in reversed(member.roles) if not role.is_default()]
		colour = member.colour
	layout = InfoLayout(plain(user.display_name), lines(
		("User", f"{user.mention} ({plain(str(user))})"),
		("ID", f"`{user.id}`"),
		("Kind", "Bot" if user.bot else None),
		("Account created", when(user.created_at)),
		("Joined", when(member.joined_at) if member else "not in this server"),
		("Boosting since", when(member.premium_since) if member and member.premium_since else None),
		(f"Roles ({len(roles)})", listed(roles, MAX_ROLES)),
	), user.display_avatar.url, colour)
	if staff_block :
		layout.add_block(*staff_block)
	return layout


def server_info(guild: discord.Guild) -> InfoLayout :
	members = guild.member_count
	if members is not None and guild.chunked :  # otherwise only some members are known, so bots can't be counted
		members = f"{members:,} (bots: {sum(member.bot for member in guild.members):,})"
	elif members is not None :
		members = f"{members:,}"
	channels = [f"{count} {kind}" for kind, count in (
		("text", len(guild.text_channels)), ("voice", len(guild.voice_channels)), ("stage", len(guild.stage_channels)),
		("forum", len(guild.forums)), ("categories", len(guild.categories))) if count]
	return InfoLayout(plain(guild.name or "This server"), lines(
		("About", plain(guild.description[:MAX_DESCRIPTION]) if guild.description else None),
		("ID", f"`{guild.id}`"),
		("Owner", f"<@{guild.owner_id}>" if guild.owner_id else "unknown"),
		("Created", when(guild.created_at)),
		("Members", members),
		("Channels", ", ".join(channels)),
		("Open threads", len(guild.threads) or None),
		("Roles", sum(not role.is_default() for role in guild.roles)),
		("Emoji and stickers", f"{len(guild.emojis)} and {len(guild.stickers)}"),
		("Boosts", f"{guild.premium_subscription_count} (level {guild.premium_tier})"),
		("Verification level", str(guild.verification_level).replace("_", " ").capitalize()),
	), guild.icon.url if guild.icon else None)


def avatar(user: discord.Member | discord.User) -> discord.ui.LayoutView :
	"""The avatar in full, and the one for this server next to it if there is one."""
	pictures = [("Avatar", user.avatar or user.default_avatar)]
	if isinstance(user, discord.Member) and user.guild_avatar :
		pictures.insert(0, ("Server avatar", user.guild_avatar))
	urls = [(label, asset.with_size(AVATAR_SIZE).url) for label, asset in pictures]
	layout = discord.ui.LayoutView(timeout=None)
	layout.add_item(discord.ui.Container(
		discord.ui.TextDisplay(f"## {plain(user.display_name)}"),
		discord.ui.MediaGallery(*(discord.MediaGalleryItem(url, description=label) for label, url in urls)),
		discord.ui.ActionRow(*(discord.ui.Button(label=f"Open {label.lower()}", url=url) for label, url in urls))))
	return layout


def role_info(role: discord.Role) -> InfoLayout :
	guild = role.guild
	count = guild.member_count if role.is_default() else len(role.members)
	if count is None :
		members = "unknown"
	else :
		members = f"{count:,}" if role.is_default() or guild.chunked else f"at least {count:,}"
	allowed = dangerous_in(role.permissions) + [name for name in NOTABLE_PERMISSIONS if getattr(role.permissions, name)]
	if role.permissions.administrator :
		allowed = ["administrator"]  # which includes the rest
	icon = role.display_icon
	return InfoLayout(plain(role.name), lines(
		("Role", role.mention),
		("ID", f"`{role.id}`"),
		("Icon", icon if isinstance(icon, str) else None),
		("Colour", f"`{role.colour}`" if role.colour.value else "none"),
		("Created", when(role.created_at)),
		("Members", members),
		("Position", f"{role.position} of {len(guild.roles) - 1}" if role.position and guild.get_role(role.id) else None),
		("Shown separately", "yes" if role.hoist else "no"),
		("Can be mentioned by everyone", "yes" if role.mentionable else "no"),
		("Managed by", _manager(role)),
		("Key permissions", ", ".join(humanize_permission(name) for name in allowed) or "none"),
	), icon.url if isinstance(icon, discord.Asset) else None, role.colour)


def _manager(role: discord.Role) -> str | None :
	"""Who hands the role out, for roles that staff can't give."""
	if role.is_premium_subscriber() :
		return "Discord, for boosting"
	if role.is_bot_managed() :
		return f"<@{role.tags.bot_id}>"
	return "an integration" if role.managed else None
