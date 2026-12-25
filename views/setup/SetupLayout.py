"""The screens of /setup (runbook item 11-4): pick modules, see what they do, answer a page per module, set the time zone,
and read the permission check. classes/setup/Setup.py does the work and checks it.

One private message that changes with every step. Nothing is switched on before the second screen's button, and nothing
is saved before a page's own button. Whoever stops halfway keeps what was saved, and can run /setup again.
"""
import logging
import os

import discord

from classes import configsetup
from classes.automation.common import Refused
from classes.kernel import Modules, ServerTime
from classes.setup import Setup
from classes.setup.steps import CHANNEL_KINDS, CHOICE, Question, ROLE, SWITCH
from classes.support.Transformers import CHANNEL_TYPES
from classes.templating import fit
from project.data import BOT_NAME

NO_PINGS = discord.AllowedMentions.none()
# Under the 15 minutes that Discord lets a private message change after a click.
TIMEOUT = 840
# Discord allows 4,000 characters on one screen.
SCREEN, PART = 3600, 1400
ON, OFF = "on", "off"


def dashboard_button() -> discord.ui.Button | None :
	url = os.getenv("DASHBOARD_URL")
	return discord.ui.Button(label="Do this on the dashboard", style=discord.ButtonStyle.link, url=url) if url else None


async def open_setup(interaction: discord.Interaction) -> None :
	"""Starts setup in a private message, for /setup and the buttons of the welcome message."""
	if interaction.guild is None or not interaction.user.guild_permissions.manage_guild :
		await interaction.response.send_message("You need Manage Server to set me up.", ephemeral=True)
		return
	if Modules.outside_beta(interaction.guild.id) :
		await interaction.response.send_message(f"❌ {Modules.NOT_IN_BETA}", ephemeral=True)
		return
	await interaction.response.send_message(view=SetupLayout(interaction.user), ephemeral=True, allowed_mentions=NO_PINGS)


class ZoneModal(discord.ui.Modal) :
	"""Asks for a city or time zone."""

	def __init__(self, layout: "SetupLayout") :
		super().__init__(title="The server's time zone")
		self.layout = layout
		self.zone = discord.ui.TextInput(max_length=100, placeholder="Amsterdam")
		self.add_item(discord.ui.Label(text="A city near you", description="Or a name such as Europe/Amsterdam",
		                               component=self.zone))

	async def on_submit(self, interaction: discord.Interaction) -> None :
		await self.layout.save_zone(interaction, self.zone.value)


class SetupLayout(discord.ui.LayoutView) :
	"""Guided setup, one screen at a time."""

	def __init__(self, member: discord.Member) :
		super().__init__(timeout=TIMEOUT)
		self.member = member
		self.modules: list[str] = []
		self.pages: list[Setup.Page] = []
		self.at = 0
		# What is picked on this page and not saved yet: IDs, values, or a switch.
		self.picked: dict[str, list | bool] = {}
		self.refused: dict[str, str] = {}
		self.notes: list[str] = []
		self.busy = False
		self.show_start()

	@property
	def guild(self) -> discord.Guild :
		return self.member.guild

	# == Every screen ==

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		"""Asked again on every click: they can have lost the permission since the command."""
		if interaction.user.id != self.member.id :
			why = "Only the person who started this setup can use it."
		elif not interaction.user.guild_permissions.manage_guild :
			why = "You need Manage Server to set me up."
		else :
			self.member = interaction.user
			return True
		await interaction.response.send_message(why, ephemeral=True)
		return False

	async def on_error(self, interaction: discord.Interaction, error: Exception, item, /) -> None :
		logging.error(f"Setup failed in {interaction.guild_id}: {type(error).__name__}", exc_info=error)
		self.busy = False
		text = "Something went wrong. What was saved before stays. Try again, or start over with `/setup`."
		send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
		try :
			await send(text, ephemeral=True)
		except discord.HTTPException as e :
			logging.info(f"Couldn't tell someone that setup failed: {type(e).__name__}")

	def _draw(self, *parts: str | discord.ui.Item, buttons: list[discord.ui.Button | None]) -> None :
		"""Fills the screen. The texts together stay within Discord's limit."""
		self.clear_items()
		room, items = SCREEN, []
		for part in parts :
			if isinstance(part, str) :
				part = fit(part, max(room, 1))
				room -= len(part)
				part = discord.ui.TextDisplay(part)
			items.append(part)
		self.add_item(discord.ui.Container(*items, accent_colour=discord.Colour.purple()))
		if shown := [button for button in buttons if button is not None] :
			self.add_item(discord.ui.ActionRow(*shown))

	@staticmethod
	def _button(label: str, callback, style=discord.ButtonStyle.grey) -> discord.ui.Button :
		button = discord.ui.Button(label=label, style=style)
		button.callback = callback
		return button

	@staticmethod
	def _row(select, callback) -> discord.ui.ActionRow :
		"""A menu in its row. `callback(interaction, values)` runs on every pick."""
		async def picked(interaction: discord.Interaction) -> None :
			await callback(interaction, select.values)

		select.callback = picked
		return discord.ui.ActionRow(select)

	async def _update(self, interaction: discord.Interaction) -> None :
		if interaction.response.is_done() :
			await interaction.edit_original_response(view=self, allowed_mentions=NO_PINGS)
		else :
			await interaction.response.edit_message(view=self, allowed_mentions=NO_PINGS)

	# == 1. Which modules ==

	def show_start(self, problem: str | None = None) -> None :
		presets = [self._button(preset.label, self._choose(preset.modules), discord.ButtonStyle.blurple)
		           for preset in Setup.PRESETS.values()]
		choices = Modules.switchable()
		menu = discord.ui.Select(placeholder="Or pick modules yourself", max_values=min(len(choices), 25), options=[
			discord.SelectOption(label=module.label, value=module.name, description=fit(module.description, 100))
			for module in choices[:25]])

		async def chosen(interaction: discord.Interaction, values: list[str]) -> None :
			await self._choose(values)(interaction)

		self._draw(f"## Set up {BOT_NAME}\nEverything I do belongs to a module, and you choose which ones are on. Start with a set:\n"
		           + "\n".join(f"- **{preset.label}**, {preset.description}"
		                       + (f": {', '.join(Modules.get(name).label for name in preset.modules)}" if preset.chosen else "")
		                       for preset in Setup.PRESETS.values()),
		           "First you see what your choice does; nothing is switched on yet. I don't make channels or roles for you: pick "
		           "ones you have, and make a channel only staff can see for the logs before you start.",
		           *([f"❌ {problem}"] if problem else []),
		           discord.ui.ActionRow(*presets), self._row(menu, chosen), buttons=[dashboard_button()])

	def _choose(self, modules) :
		async def pressed(interaction: discord.Interaction) -> None :
			self.modules = Setup.in_order(modules)
			self.show_choice()
			await self._update(interaction)
		return pressed

	# == 2. What that does ==

	def show_choice(self, problem: str | None = None) -> None :
		guild = self.guild
		on = [name for name in self.modules if Modules.is_enabled(guild.id, name)]
		lines = [f"- **{Modules.get(name).label}**{' (on already)' if name in on else ''}: {Modules.get(name).description}"
		         for name in self.modules]
		all_on = len(on) == len(self.modules)
		starts = Setup.starts(guild, self.modules)
		what = ("### ⚠️ These go on at once\nThey were set up here before, and work again as soon as the module is on:\n"
		        + "\n".join(f"- {line}" for line in starts)) if starts else \
			"Nothing here deletes messages or punishes anyone until you choose that on the next pages."
		self._draw(*([f"❌ {problem}"] if problem else []), what, "## Your choice\n" + "\n".join(lines), buttons=[
			self._button("Continue" if all_on else "Switch on and continue", self._switch_on, discord.ButtonStyle.green),
			self._button("Back", self._back), dashboard_button()])

	async def _back(self, interaction: discord.Interaction) -> None :
		self.show_start()
		await self._update(interaction)

	async def _switch_on(self, interaction: discord.Interaction) -> None :
		await interaction.response.defer()
		if self.busy :
			return
		self.busy = True
		try :
			Setup.switch_on(self.member, self.modules)
		except Refused as refused :
			self.show_choice(str(refused))
		else :
			self.pages, self.at = Setup.pages(self.member, self.modules), 0
			# A page without a question for this member is only a remark at the end.
			self.notes = [line for page in self.pages if not page.questions for line in page.not_yours]
			self.pages = [page for page in self.pages if page.questions]
			self._show_page()
		finally :
			self.busy = False
		await self._update(interaction)

	# == 3. A page per module ==

	def _show_page(self) -> None :
		"""The page we're at, or the time zone after the last one."""
		if self.at >= len(self.pages) :
			self.show_zone()
			return
		page = self.pages[self.at]
		module = Modules.get(page.step.module)
		parts: list = [f"## {module.label} ({self.at + 1} of {len(self.pages)})\n-# Leave empty what you don't need."]
		for question in page.questions :
			why = self.refused.get(question.key)
			parts += [fit(f"### {question.label}\n{question.text(self.guild)}" + (f"\n❌ {why}" if why else ""), PART),
			          self._menu(question)]
		if page.not_yours :
			parts.append("-# " + "\n-# ".join(page.not_yours))
		self._draw(*parts, buttons=[self._button("Save and continue", self._save, discord.ButtonStyle.green),
		                            self._button("Skip", self._skip), self._button("Finish now", self._finish),
		                            dashboard_button()])

	def _menu(self, question: Question) -> discord.ui.ActionRow :
		"""The picker, with what is picked or set now."""
		now = self.picked.get(question.key, question.current(self.guild))

		async def picked(interaction: discord.Interaction, values: list) -> None :
			if question.kind == SWITCH :
				self.picked[question.key] = values[0] == ON
			else :
				self.picked[question.key] = [value if question.kind == CHOICE else value.id for value in values]
			await interaction.response.defer()  # Discord keeps showing the pick

		if question.kind == SWITCH :
			select = discord.ui.Select(options=[discord.SelectOption(label="Leave it off", value=OFF, default=not now),
			                                    discord.SelectOption(label="Switch it on", value=ON, default=bool(now))])
			if question.current(self.guild) :
				select.options[0].label, select.options[1].label = "Switch it off", "Leave it on"
			return self._row(select, picked)
		some = {"min_values" : 0, "max_values" : question.most}
		if question.kind == CHOICE :
			select = discord.ui.Select(placeholder=question.label, options=[
				discord.SelectOption(label=label, value=value, description=fit(text, 100), default=value in now)
				for value, label, text in question.options], **some)
			return self._row(select, picked)
		is_role = question.kind == ROLE
		find = self.guild.get_role if is_role else self.guild.get_channel
		kind = discord.SelectDefaultValueType.role if is_role else discord.SelectDefaultValueType.channel
		some |= {"placeholder" : question.label, "default_values" : [
			discord.SelectDefaultValue(id=i, type=kind) for i in now if find(i)][:question.most]}
		if is_role :
			return self._row(discord.ui.RoleSelect(**some), picked)
		types = [kind for channel in CHANNEL_KINDS[question.kind] for kind in CHANNEL_TYPES[channel]]
		return self._row(discord.ui.ChannelSelect(channel_types=types, **some), picked)

	def _answers(self, page: Setup.Page) -> dict[str, list | bool] :
		"""What was picked, looked up in the server."""
		found = {}
		for question in page.questions :
			value = self.picked.get(question.key)
			if value is None or question.kind in (SWITCH, CHOICE) :
				if value is not None :
					found[question.key] = value
				continue
			find = self.guild.get_role if question.kind == ROLE else self.guild.get_channel
			things = [find(i) for i in value]
			if None in things :
				self.refused[question.key] = "I can't find what you picked: it was deleted, or I can't see it. Pick something else."
			else :
				found[question.key] = things
		return found

	async def _save(self, interaction: discord.Interaction) -> None :
		await interaction.response.defer()
		if self.busy :  # a second click while the first one is still saving
			return
		self.busy = True
		try :
			page, self.refused = self.pages[self.at], {}
			answers = self._answers(page)
			if not self.refused :
				saved = await Setup.save(self.member, page.step.module, answers)
				self.refused = saved.refused
				self.notes += saved.notes
			if self.refused :  # the rest is saved, and shows as set
				self.picked = {key : value for key, value in self.picked.items() if key in self.refused or page.step.together}
			else :
				self._turn()
			self._show_page()
		finally :
			self.busy = False
		await self._update(interaction)

	def _turn(self) -> None :
		self.at, self.picked, self.refused = self.at + 1, {}, {}

	async def _skip(self, interaction: discord.Interaction) -> None :
		if self.busy :
			await interaction.response.defer()
			return
		self._turn()
		self._show_page()
		await self._update(interaction)

	# == 4. The time zone ==

	def show_zone(self, problem: str | None = None) -> None :
		zone = ServerTime.zone_name(self.guild.id)

		async def ask(interaction: discord.Interaction) -> None :
			await interaction.response.send_modal(ZoneModal(self))

		self._draw(f"## Time zone\nFor everything I do at a set time, such as the weekly digest and scheduled locks. It's "
		           f"**{zone}** now.", *([f"❌ {problem}"] if problem else []), buttons=[
			self._button("Change it", ask, discord.ButtonStyle.blurple),
			self._button(f"Keep {zone}"[:80], self._finish, discord.ButtonStyle.green)])

	async def save_zone(self, interaction: discord.Interaction, text: str) -> None :
		if not await self.interaction_check(interaction) :
			return
		try :
			Setup.set_zone(self.member, text)
		except Refused as refused :
			self.show_zone(str(refused))
			await self._update(interaction)
		else :
			await self._finish(interaction)

	# == 5. The check ==

	async def _finish(self, interaction: discord.Interaction) -> None :
		"""What to do next, and then the permission check of everything that is on."""
		await interaction.response.defer()
		if self.busy :
			return
		self.busy = True
		self.stop()
		notes = [f"- {note}" for note in self.notes]
		self._draw("## Setup is done\nHere is what you can do next. Change your modules with `/modules switch`, or run `/setup` again.",
		           "\n".join(f"- {line}" for line in Setup.next_steps(self.guild, self.modules)),
		           *(["### Good to know\n" + "\n".join(notes)] if notes else []),
		           "-# Below is the permission check: what I still need. Run it again with `/config permissioncheck`.",
		           buttons=[dashboard_button()])
		await self._update(interaction)
		for embed in configsetup.embeds(configsetup.audit(self.guild, [self.member])) :
			await interaction.followup.send(embed=embed, ephemeral=True, allowed_mentions=NO_PINGS)
