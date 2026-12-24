"""What a ticket panel looks like, and its buttons (section 07, runbook item 07-2).

The buttons are discord.py dynamic items with the custom id `fm:ticket:open:<type id>`, like the role panels': main.py
registers TicketButton once at boot, a click is matched by its custom id, and everything else is read from the database.
So a panel posted months ago keeps working after a restart.
"""
import logging

import discord

from classes.automation import Embeds
from classes.automation.common import Refused
from classes.kernel import Modules
from classes.roles.RolePicks import say
from classes.templating import fit, render as fill
from database.database import TicketPanels, TicketTypes
from database.transactions.TicketTransactions import TicketTransactions

TEMPLATE = r"fm:ticket:open:(?P<type>[0-9]{1,18})"
DEFAULT_TEXT = "Press a button to contact the staff of **{server}**."
GONE = "This kind of ticket no longer exists."


class TicketButton(discord.ui.DynamicItem[discord.ui.Button], template=TEMPLATE) :
	"""A ticket type's button on a panel. Its custom id names the type."""

	def __init__(self, button: discord.ui.Button, type_id: int) :
		super().__init__(button)
		self.type_id = type_id

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(item, int(match["type"]))

	async def callback(self, interaction: discord.Interaction) :
		try :
			kind, guild = TicketTransactions().type(self.type_id), interaction.guild
			if kind is None or guild is None or kind.server_id != guild.id :
				await say(interaction, GONE)
			elif not Modules.is_enabled(guild.id, Modules.TICKETS) :
				await say(interaction, str(Modules.ModuleDisabled(Modules.get(Modules.TICKETS))))
			else :
				await self._open(interaction, kind)
		except discord.NotFound :  # too late: Discord already told the member that it failed
			logging.warning(f"A click on ticket type {self.type_id} expired before it could be answered")
		except Exception as e :
			logging.error(f"Ticket type {self.type_id} failed on a click: {e}", exc_info=True)
			await say(interaction, "Something went wrong; the error has been logged.")

	@staticmethod
	async def _open(interaction: discord.Interaction, kind: TicketTypes) -> None :
		from classes.tickets import Tickets  # here, because Tickets needs this file to load
		try :
			await Tickets.begin(interaction, kind)
		except Refused as refused :
			await say(interaction, str(refused))


def render(guild: discord.Guild, panel: TicketPanels, types: list[TicketTypes]) -> dict :
	"""The panel's message, as arguments for send() and edit(). No buttons without types."""
	context = {"server" : lambda : discord.utils.escape_mentions(guild.name), "member_count" : lambda : guild.member_count or 0}
	embed = None if panel.embed_id is None else Embeds.saved_embed(guild.id, panel.embed_id, context)
	text = panel.text or (None if embed else DEFAULT_TEXT)
	message = {}
	if text :
		message["content"] = fit(fill(text, context))
	if embed :
		message["embed"] = embed
	if types :
		message["view"] = discord.ui.View(timeout=None)
		for kind in types :
			message["view"].add_item(TicketButton(discord.ui.Button(
				label=kind.name, emoji=_emoji(guild, kind), custom_id=f"fm:ticket:open:{kind.id}"), kind.id))
	return message


def _emoji(guild: discord.Guild, kind: TicketTypes) -> str | None :
	"""The type's emoji, unless it's one of the server's own that was deleted: Discord would refuse the whole panel."""
	if not kind.emoji :
		return None
	emoji = discord.PartialEmoji.from_str(kind.emoji)
	return kind.emoji if emoji.id is None or guild.get_emoji(emoji.id) else None
