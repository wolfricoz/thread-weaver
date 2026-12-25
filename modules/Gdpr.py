"""/gdpr: a member's own data. See it, or have it deleted. Always on (core), since these are rights, not a feature.

Neither command takes a member as an option: they work on whoever runs them, in any server or in a DM with the bot.
"""
import asyncio
import io

import discord
from discord import app_commands
from discord.ext.commands import Bot, GroupCog

from classes.gdpr import Registry, Removal
from classes.gdpr.Export import build_file, build_summary
from classes.gdpr.Registry import Section
from classes.standing import Gdpr as _standing  # noqa: F401 (registers member standing)
from project.data import BOT_NAME
from views.buttons.GdprRemoval import CancelRemoval, RequestRemoval

# Also in modules/General.py and docs/privacypolicy.md.
PRIVACY_EMAIL = "rico@strykerdevelopment.com"
# Discord allows 2000 characters; this leaves room for one more line.
MAX_TEXT = 1900


class Gdpr(GroupCog, name="gdpr", description="See the data stored about you, or have it deleted") :
	"""See the data the bot stores about you, or have it deleted."""

	def __init__(self, bot: Bot) :
		self.bot = bot
		# Members whose copy is being made: reading everything takes work, so one at a time each.
		self._busy: set[int] = set()

	@app_commands.command(name="data", description="Get a copy of the data stored about you")
	async def data(self, interaction: discord.Interaction) :
		"""
		Sends you a copy of everything the bot stores about you, on every server, in a direct message. If your direct
		messages are closed, you get it here, where only you can see it.

		**Permissions:**
		- None, available to everyone. You can only see your own data.
		"""
		user = interaction.user
		await interaction.response.defer(ephemeral=True, thinking=True)
		if user.id in self._busy :
			await interaction.followup.send("I'm already working on it.", ephemeral=True)
			return
		self._busy.add(user.id)
		try :
			live = await Registry.collect_live(self.bot, user.id)
			summary, content = await asyncio.to_thread(self._copy, user.id, live)
		finally :
			self._busy.discard(user.id)

		def attachment() -> discord.File :
			return discord.File(io.BytesIO(content.encode()), "your-data.txt")

		try :
			await user.send(summary, file=attachment())
		except discord.HTTPException :
			await interaction.followup.send(f"I couldn't send you a direct message, so here it is. Only you can see "
			                                f"this.\n\n{summary}", file=attachment(), ephemeral=True)
			return
		await interaction.followup.send("I sent you a direct message with your data.", ephemeral=True)

	@staticmethod
	def _copy(user_id: int, live: list[Section]) -> tuple[str, str] :
		sections = Registry.collect(user_id) + live
		return build_summary(user_id, sections), build_file(user_id, sections)

	@app_commands.command(name="removal", description="Have the data stored about you deleted, or cancel that")
	async def removal(self, interaction: discord.Interaction) :
		"""
		Deletes what the bot stores about you, on every server. You first see what will be deleted and what stays, and
		have to confirm. It is deleted after 30 days; until then you can use this command again to cancel. Servers that
		lose data about you are told.

		Some things stay until their own time is up, because servers need them to keep their community safe: warnings and
		other cases for 3 years, who used staff mode or decided on it for 1 year, roles that anti-nuke took for at most 90 days, and
		who changed permissions for 7 days.

		**Permissions:**
		- None, available to everyone. You can only have your own data deleted.
		"""
		user = interaction.user
		await interaction.response.defer(ephemeral=True, thinking=True)
		pending = Removal.pending(user.id)
		if pending :
			await interaction.followup.send(f"Your data will be deleted on or shortly after {pending}.",
			                                view=CancelRemoval(user.id), ephemeral=True)
			return
		sections = await asyncio.to_thread(Registry.collect, user.id)
		if any(section.to_erase for section in sections) :
			await interaction.followup.send(self._question(sections), view=RequestRemoval(user.id), ephemeral=True)
			return
		nothing = f"{BOT_NAME} has nothing about you that can be deleted."
		await interaction.followup.send(self._fit(*("\n".join([nothing, *self._stays(sections, details)])
		                                            for details in (True, False))), ephemeral=True)

	@staticmethod
	def _question(sections: list[Section]) -> str :
		def build(details: bool, why_it_stays: bool) -> str :
			lines = [f"**Delete your data?**\n{BOT_NAME} deletes this after {Removal.days_left()} days, on every server. "
			         f"Until then you can cancel."]
			for section in sections :
				if section.to_erase :
					number = "" if section.failed else f" ({len(section.erasable)})"
					lines.append(f"- **{section.source.title}**{number}" + (f": {section.source.on_removal}" if details else ""))
			lines += Gdpr._stays(sections, why_it_stays)
			lines.append("Servers that have this data will be told in their moderation log.")
			return "\n".join(lines)

		return Gdpr._fit(build(True, True), build(False, True), build(False, False))

	@staticmethod
	def _fit(*texts: str) -> str :
		"""The first text that fits in a message; each next one leaves out more details."""
		if len(texts[0]) <= MAX_TEXT :
			return texts[0]
		return next((text for text in texts[1 :] if len(text) <= MAX_TEXT), texts[-1]) + \
			"\nThe file from `/gdpr data` explains each of these."

	@staticmethod
	def _stays(sections: list[Section], details: bool = True) -> list[str] :
		"""What a removal leaves alone, and where to ask about it."""
		lines = [f"- **{section.source.title}**" + (f": {section.source.on_removal}" if details else "")
		         for section in sections if (section.records or section.failed) and not section.to_erase]
		return ["\n**This stays:**", *lines, f"Questions? Email `{PRIVACY_EMAIL}`."] if lines else []


async def setup(bot: Bot) :
	await bot.add_cog(Gdpr(bot))
