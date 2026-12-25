"""What /boostrole choose shows: a private menu with the ready-made roles (classes/boosts/ReadyRoles.py).

After a pick the same message shows the answer, with the menu again under it. No role is preselected: Discord ignores a
pick that is already selected, and then somebody couldn't try again after a refusal.
"""
from collections.abc import Awaitable, Callable
from functools import partial

import discord

from classes.boosts import ReadyRoles
from classes.boosts.Perks import GRACE


def explanation(member: discord.Member) -> str :
	has = ", ".join(role.mention for role in ReadyRoles.held(member))
	return (f"**Pick a role**\nYou get one of these while you boost the server. Picking another one swaps it.\n"
	        f"You have: {has or 'none yet'}\n"
	        f"-# You lose it {GRACE.days} days after your boost ends, unless you boost again.")


class ReadyRoleMenu(discord.ui.View) :
	"""The roles a booster can pick one of, and a button to have none."""

	def __init__(self, options: list[discord.Role]) :
		super().__init__(timeout=300)
		self.role.options = [discord.SelectOption(label=role.name, value=str(role.id)) for role in options]

	@discord.ui.select(placeholder="Pick a role", row=0)
	async def role(self, interaction: discord.Interaction, select: discord.ui.Select) :
		await self._answer(interaction, partial(ReadyRoles.choose, interaction.user, int(select.values[0])))

	@discord.ui.button(label="No role", style=discord.ButtonStyle.grey, row=1)
	async def none(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await self._answer(interaction, partial(ReadyRoles.give_back, interaction.user))

	async def _answer(self, interaction: discord.Interaction, work: Callable[[], Awaitable[str]]) -> None :
		"""Hides the menu while the work waits in the queue, so nobody can click on."""
		async def show(text: str) -> None :
			options = ReadyRoles.options(interaction.guild)
			await interaction.edit_original_response(content=text, view=ReadyRoleMenu(options) if options else None,
			                                         allowed_mentions=discord.AllowedMentions.none())

		self.stop()
		await interaction.response.edit_message(content="One moment…", view=None)
		ReadyRoles.answer_later(interaction, work, show)
