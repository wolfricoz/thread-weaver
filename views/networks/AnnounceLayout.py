"""The panel for a network announcement: a preview, other words for single servers, and only then the button that posts it.
See classes/networks/Announcements.py.

Each preview is a private message of its own, exactly as the server gets it."""
import logging

import discord

from classes.automation.common import Refused, pages
from classes.kernel import Modules
from classes.networks import Networks
from classes.networks.Announcements import Announcement, PLACEHOLDERS, sender_network
from classes.roles.RolePicks import say
from classes.templating import fit
from views.automation.AnswerModal import AnswerModal

TIMEOUT = 840
# Of the 4,000 characters Discord allows in one panel.
LIST_ROOM = 3000
TITLE = "The announcement"


def ask_first(announcement: Announcement) -> AnswerModal :
	"""The form that /network announce opens. The preview follows."""
	async def save(interaction: discord.Interaction, text: str, embed: str) -> None :
		announcement.write(interaction.user, text, embed)
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			await announcement.look()
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
			return
		await AnnouncePanel(announcement, interaction.user.id).send(interaction)

	return AnswerModal(TITLE, save, shared=PLACEHOLDERS)


class AnnouncePanel(discord.ui.LayoutView) :
	"""Shows where an announcement goes, and posts it when the sender says so."""

	def __init__(self, announcement: Announcement, runner_id: int) :
		super().__init__(timeout=TIMEOUT)
		self.announcement, self.runner_id = announcement, runner_id
		# The server that is previewed.
		self.picked: int | None = next(iter(announcement.ready), None)
		self.render()

	# == What it shows ==

	def render(self, note: str = "") -> None :
		draft = self.announcement
		lines = ["### Announcement", *draft.lines()]
		if draft.own :
			lines.append(f"\nWith their own words: {', '.join(self._name(server_id) for server_id in draft.own)}")
		if self.picked is not None and not note :
			lines.append(f"\nThe preview below is how **{self._name(self.picked)}** gets it. Nothing is posted yet, and "
			             f"nobody gets a ping.")
		self.clear_items()
		self.add_item(discord.ui.Container(discord.ui.TextDisplay(fit("\n".join(lines), LIST_ROOM)),
		                                   *([discord.ui.TextDisplay(note)] if note else self._controls()),
		                                   accent_colour=discord.Colour.purple()))

	def _name(self, server_id: int) -> str :
		return Networks.name_of(self.announcement.bot, server_id)

	def _controls(self) -> list[discord.ui.Item] :
		draft, rows = self.announcement, []
		if draft.ready :
			options = [discord.SelectOption(label=self._plain_name(server_id), value=str(server_id), default=server_id == self.picked)
			           for server_id in draft.ready]
			select = discord.ui.Select(placeholder="Preview another server", options=options[:25])
			select.callback = self._pick(select)
			rows.append(discord.ui.ActionRow(select))
			rows.append(discord.ui.ActionRow(
				self._button(f"Post in {len(draft.ready)} server{'s' * (len(draft.ready) != 1)}", self.post, discord.ButtonStyle.green),
				self._button("Change it for all", self.change_all),
				self._button("Change it for this server", self.change_one),
				self._button("Cancel", self.cancel, discord.ButtonStyle.red)))
		else :
			rows.append(discord.ui.TextDisplay("There is no server where I can post it. Fix that first, then run the command again."))
		return rows

	def _plain_name(self, server_id: int) -> str :
		"""A menu shows no formatting, so here the name isn't escaped."""
		guild = self.announcement.bot.get_guild(server_id)
		return guild.name[:100] if guild else str(server_id)

	@staticmethod
	def _button(label: str, callback, style=discord.ButtonStyle.grey) -> discord.ui.Button :
		button = discord.ui.Button(label=label, style=style)
		button.callback = callback
		return button

	async def send(self, interaction: discord.Interaction) -> None :
		await interaction.followup.send(view=self, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
		await self._preview(interaction)

	async def _preview(self, interaction: discord.Interaction) -> None :
		guild = None if self.picked is None else self.announcement.bot.get_guild(self.picked)
		if guild is not None :
			await interaction.followup.send(**self.announcement.filled(guild), ephemeral=True)

	# == What it does ==

	def _pick(self, select: discord.ui.Select) :
		async def picked(interaction: discord.Interaction) -> None :
			self.picked = int(select.values[0])
			self.render()
			await interaction.response.edit_message(view=self)
			await self._preview(interaction)
		return picked

	async def change_all(self, interaction: discord.Interaction) -> None :
		await self._ask(interaction, None)

	async def change_one(self, interaction: discord.Interaction) -> None :
		await self._ask(interaction, self.picked)

	async def _ask(self, interaction: discord.Interaction, server_id: int | None) -> None :
		draft = self.announcement
		wording = draft.shared if server_id is None else draft.wording(server_id)

		async def save(submitted: discord.Interaction, text: str, embed: str) -> None :
			draft.write(submitted.user, text, embed, server_id)
			await submitted.response.defer(ephemeral=True, thinking=True)
			try :
				await draft.look()  # with an embed the bot needs one permission more
			except Refused as refused :
				await say(submitted, f"❌ {refused}")
				return
			# A new panel: after "Try again" the form no longer belongs to this one. Both show the same announcement.
			panel = AnnouncePanel(draft, self.runner_id)
			if server_id in draft.ready :
				panel.picked = server_id
				panel.render()
			await panel.send(submitted)

		title = TITLE if server_id is None else "The announcement for this server"
		await interaction.response.send_modal(AnswerModal(title, save, wording.text, wording.name, shared=PLACEHOLDERS))

	async def cancel(self, interaction: discord.Interaction) -> None :
		self.announcement.posted = True  # an older panel of this announcement can't post it either
		self.render("Cancelled. Nothing was posted.")
		await interaction.response.edit_message(view=self)
		self.stop()

	async def post(self, interaction: discord.Interaction) -> None :
		async def tell(lines: list[str]) -> None :
			for page in pages(lines) :
				await say(interaction, page)

		await interaction.response.defer()
		try :
			await self.announcement.post(interaction.user, tell)
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
			return
		self.render("Posting it now. You get a list of where it was posted.")
		await interaction.edit_original_response(view=self)
		self.stop()

	# == Who may use it ==

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		"""Asked on every click: the sender can have lost their access since the command."""
		try :
			if interaction.user.id != self.runner_id :
				raise Refused("Only the person who ran this command can use this.")
			if not Modules.is_enabled(interaction.guild.id, Modules.NETWORKS) :
				raise Refused("The Networks module is off.")
			sender_network(interaction.user)
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
			return False
		return True

	async def on_error(self, interaction: discord.Interaction, error: Exception, item, /) -> None :
		# Only the kind of error: its text can quote the announcement.
		logging.error(f"The announcement panel failed in {interaction.guild_id}: {type(error).__name__}")
		try :
			await say(interaction, "Something went wrong. Look in the channels before you try again.")
		except discord.HTTPException as e :
			logging.info(f"Couldn't tell someone that the announcement panel failed: {e.status}")
