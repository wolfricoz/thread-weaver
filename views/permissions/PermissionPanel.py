"""The part of a panel that sets permissions to allow, deny or neutral: for mass-set and the template editor."""
import discord

from classes.permissions import Overrides
from classes.permissions.Overrides import Override
from classes.support.PermissionNotice import humanize_permission
from classes.templating import fit
from views.permissions.RunnerOnly import RunnerOnly

TIMEOUT = 840
ALLOW, DENY, NEUTRAL = "allow", "deny", "neutral"
# Every permission a channel override can have, in two menus: a menu holds 25.
VOICE_NAMES = {name for name, held in discord.Permissions.voice() if held} | {"request_to_speak"}
_ALL = Overrides.names_of(discord.Permissions.all_channel().value)
MENUS = {
	"Permissions: general, text and forums" : [name for name in _ALL if name not in VOICE_NAMES],
	"Permissions: voice"                    : [name for name in _ALL if name in VOICE_NAMES],
}


def in_words(override: Override, neutral: int = 0) -> str :
	"""An override as text: "deny Send Messages; neutral Connect"."""
	parts = [f"{verb} {', '.join(humanize_permission(name) for name in Overrides.names_of(value))}"
	         for verb, value in ((ALLOW, override.allow), (DENY, override.deny), (NEUTRAL, neutral)) if value]
	return "; ".join(parts) or "nothing yet"


class PermissionPanel(RunnerOnly, discord.ui.LayoutView) :
	"""Base for a private panel that ends in a set of permissions. Subclasses fill parts() and set_state()."""

	def __init__(self, runner_id: int) :
		super().__init__(timeout=TIMEOUT)
		self.runner_id = runner_id
		self.picked: dict[str, set[str]] = {menu : set() for menu in MENUS}

	def parts(self) -> list[discord.ui.Item] :
		"""What the panel shows, from the current state."""
		raise NotImplementedError

	def set_state(self, state: str, permissions: int) -> str | None :
		"""Allows, denies or neutralises the permissions. Returns what's missing first, or None."""
		raise NotImplementedError

	def render(self) -> None :
		self.clear_items()
		self.add_item(discord.ui.Container(*self.parts(), accent_colour=discord.Colour.purple()))

	async def refresh(self, interaction: discord.Interaction) -> None :
		self.render()
		await interaction.response.edit_message(view=self, allowed_mentions=discord.AllowedMentions.none())

	@staticmethod
	async def tell(interaction: discord.Interaction, text: str) -> None :
		await interaction.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

	@staticmethod
	def text(content: str, room: int = 1200) -> discord.ui.TextDisplay :
		return discord.ui.TextDisplay(fit(content, room))

	@staticmethod
	def button(label: str, callback, style=discord.ButtonStyle.grey) -> discord.ui.Button :
		button = discord.ui.Button(label=label, style=style)
		button.callback = callback
		return button

	@staticmethod
	def menu(select: discord.ui.Item, picked) -> discord.ui.ActionRow :
		"""A menu in its row. `picked(interaction, values)` runs on every pick."""
		async def callback(interaction: discord.Interaction) :
			await picked(interaction, select.values)

		select.callback = callback
		return discord.ui.ActionRow(select)

	def permission_rows(self) -> list[discord.ui.ActionRow] :
		"""The permission menus, and the buttons that say what to do with the picked ones."""
		rows = []
		for menu, names in MENUS.items() :
			select = discord.ui.Select(placeholder=menu, min_values=0, max_values=len(names), options=[
				discord.SelectOption(label=humanize_permission(name), value=name, default=name in self.picked[menu])
				for name in names])
			rows.append(self.menu(select, self._remember(menu)))
		rows.append(discord.ui.ActionRow(
			self.button("Allow", self._state(ALLOW), discord.ButtonStyle.green),
			self.button("Deny", self._state(DENY), discord.ButtonStyle.red),
			self.button("Neutral", self._state(NEUTRAL))))
		return rows

	def _remember(self, menu: str) :
		async def picked(interaction: discord.Interaction, values: list[str]) :
			self.picked[menu] = set(values)
			await interaction.response.defer()  # Discord keeps showing the pick
		return picked

	def _state(self, state: str) :
		async def pressed(interaction: discord.Interaction) :
			names = set().union(*self.picked.values())
			if not names :
				await self.tell(interaction, "Pick one or more permissions in the menus first.")
				return
			if missing := self.set_state(state, Overrides.bits(*names)) :
				await self.tell(interaction, missing)
				return
			self.picked = {menu : set() for menu in MENUS}
			await self.refresh(interaction)
		return pressed
