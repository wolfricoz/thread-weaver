"""What a role panel looks like, and its buttons and dropdown (section 05, runbook item 05-1).

render() builds the message from the database. The components are discord.py dynamic items, like the companion message in
forum posts: main.py registers both classes once at boot, a click is matched by its custom id, and everything else is
read from the database. So a panel posted months ago keeps working after a restart.

- Button: `fm:role:<panel id>:<option id>`
- Dropdown: `fm:roles:<panel id>`, with option ids as values

What a click does is in classes/roles/RolePicks.py.
"""
import logging

import discord

from classes.kernel.Queue import Queue
from classes.roles import RolePicks
from classes.roles.RolePicks import ADD_ONLY, BUTTONS, MAX, NORMAL, REMOVE_ONLY, UNIQUE
from database.database import RolePanelOptions, RolePanels
from database.transactions.RolePanelTransactions import RolePanelTransactions

BUTTON_TEMPLATE = r"fm:role:(?P<panel>[0-9]{1,18}):(?P<option>[0-9]{1,18})"
SELECT_TEMPLATE = r"fm:roles:(?P<panel>[0-9]{1,18})"
# Discord's limit for an embed's description.
MAX_TEXT = 4096
UNAVAILABLE = " (unavailable)"

HINTS = {
	NORMAL      : "Pick a role to get it. Pick it again to remove it.",
	UNIQUE      : "You can have one of these roles. Picking another one swaps it.",
	MAX         : "You can have up to {limit} of these roles. Pick one again to remove it.",
	ADD_ONLY    : "Pick a role to get it. You can't remove it here.",
	REMOVE_ONLY : "Pick a role you have to remove it.",
}


async def _clicked(interaction: discord.Interaction, panel_id: int, picked: list[int], reset: bool) -> None :
	"""Acknowledges a click within Discord's 3 seconds and queues the rest. With reset the panel is drawn again: a dropdown
	would keep showing the choice, and then the same role can't be picked twice in a row."""
	try :
		panel, options = RolePanelTransactions().get(panel_id), RolePanelTransactions().options(panel_id)
		why = RolePicks.refusal(interaction, panel)
		if why != RolePicks.GONE and (reset or any(interaction.guild.get_role(o.role_id) is None for o in options)) :
			await _draw_again(interaction, panel, options)
		elif why is None :
			await interaction.response.defer(ephemeral=True, thinking=True)
		if why :
			await RolePicks.say(interaction, why)
			return
		Queue().add(RolePicks.answer(interaction, panel_id, picked), priority=2)
	except discord.NotFound :  # too late: Discord already told the member that it failed, and no role was changed
		logging.warning(f"A click on role panel {panel_id} expired before it could be answered")
	except Exception as e :
		logging.error(f"Role panel {panel_id} failed on a click: {e}", exc_info=True)
		await RolePicks.say(interaction, "Nothing changed. Something went wrong; the error has been logged.")


async def _draw_again(interaction: discord.Interaction, panel: RolePanels, options: list[RolePanelOptions]) -> None :
	embed, view = render(interaction.guild, panel, options)
	try :
		await interaction.response.edit_message(embed=embed, view=view)
	except discord.NotFound :
		raise
	except discord.HTTPException as e :  # it can't be drawn any more, for example a bad emoji; the pick still counts
		logging.warning(f"Role panel {panel.id} couldn't be drawn again: {e}")
		await interaction.response.defer(ephemeral=True, thinking=True)


class RolePanelButton(discord.ui.DynamicItem[discord.ui.Button], template=BUTTON_TEMPLATE) :
	"""A role's button on a panel. Its custom id names the panel and the option."""

	def __init__(self, button: discord.ui.Button, panel_id: int, option_id: int) :
		super().__init__(button)
		self.panel_id = panel_id
		self.option_id = option_id

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(item, int(match["panel"]), int(match["option"]))

	async def callback(self, interaction: discord.Interaction) :
		await _clicked(interaction, self.panel_id, [self.option_id], reset=False)


class RolePanelSelect(discord.ui.DynamicItem[discord.ui.Select], template=SELECT_TEMPLATE) :
	"""The dropdown of a panel. Its custom id names the panel, its values the options."""

	def __init__(self, select: discord.ui.Select, panel_id: int) :
		super().__init__(select)
		self.panel_id = panel_id

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Select, match) :
		return cls(item, int(match["panel"]))

	async def callback(self, interaction: discord.Interaction) :
		await _clicked(interaction, self.panel_id, [int(value) for value in self.item.values], reset=True)


# == Drawing ==

def render(guild: discord.Guild, panel: RolePanels,
           options: list[RolePanelOptions]) -> tuple[discord.Embed, discord.ui.View | None] :
	"""The panel's embed and components. No components without roles: Discord refuses an empty menu."""
	hint = HINTS[panel.mode].format(limit=panel.max_roles)
	if panel.required_role_id :
		hint += f" You need <@&{panel.required_role_id}> to use this."
	text = panel.description
	if panel.style == BUTTONS :  # a dropdown shows the descriptions itself
		for option in options :
			if not option.description :
				continue
			line = f"\n{_emoji(guild, option) or '-'} **{_plain(option.label)}**: {_plain(option.description)}"
			if len(text) + len(line) + len(hint) + 10 > MAX_TEXT :
				break
			text += line
	embed = discord.Embed(title=panel.title, description=f"{text}\n\n-# {hint}".strip(), colour=discord.Colour.blurple())
	if not options :
		return embed, None
	view = discord.ui.View(timeout=None)
	if panel.style == BUTTONS :
		for option in options :
			view.add_item(_button(guild, panel, option))
	else :
		view.add_item(_select(guild, panel, options))
	return embed, view


def _plain(text: str) -> str :
	return discord.utils.escape_markdown(text)


def _emoji(guild: discord.Guild, option: RolePanelOptions) -> str | None :
	"""The option's emoji, unless it's one of the server's own that was deleted: Discord would refuse the whole panel."""
	if not option.emoji :
		return None
	emoji = discord.PartialEmoji.from_str(option.emoji)
	return option.emoji if emoji.id is None or guild.get_emoji(emoji.id) else None


def _label(guild: discord.Guild, option: RolePanelOptions) -> str :
	if guild.get_role(option.role_id) is not None :
		return option.label
	return option.label[:80 - len(UNAVAILABLE)] + UNAVAILABLE


def _button(guild: discord.Guild, panel: RolePanels, option: RolePanelOptions) -> RolePanelButton :
	button = discord.ui.Button(label=_label(guild, option), emoji=_emoji(guild, option),
	                           disabled=guild.get_role(option.role_id) is None, custom_id=f"fm:role:{panel.id}:{option.id}")
	return RolePanelButton(button, panel.id, option.id)


def _select(guild: discord.Guild, panel: RolePanels, options: list[RolePanelOptions]) -> RolePanelSelect :
	most = {UNIQUE : 1, MAX : panel.max_roles or 1}.get(panel.mode, len(options))
	select = discord.ui.Select(
		placeholder="Pick roles to remove" if panel.mode == REMOVE_ONLY else "Pick a role" if most == 1 else "Pick your roles",
		min_values=1, max_values=min(most, len(options)), custom_id=f"fm:roles:{panel.id}",
		options=[discord.SelectOption(label=_label(guild, option), value=str(option.id), emoji=_emoji(guild, option),
		                              description=option.description) for option in options])
	return RolePanelSelect(select, panel.id)
