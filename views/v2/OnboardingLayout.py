"""The welcome message for a new server: how to set the bot up.

It can be in a channel for months, so its buttons must keep working after a restart: modules/Setup.py registers this view,
and the custom_ids never change. Both buttons open /setup (runbook item 11-4).
"""
import os

import discord

from database.transactions.ServerTransactions import ServerTransactions
from project.data import BOT_NAME, DOCS_URL
from views.setup.SetupLayout import open_setup


class OnboardingLayout(discord.ui.LayoutView) :
	"""How to set the bot up, with buttons that start it."""
	custom_id = "onboarding_layout"

	container = discord.ui.Container(
		discord.ui.TextDisplay(f"""## Thank you for inviting {BOT_NAME}! Let's get you started.

Run `/setup`, or use a button below:
1. **Set up with a preset**: pick a set of modules, such as *Forum community* or *Safety*.
2. **Choose modules**: switch on only what you want.
3. **Dashboard**: do the same on the website.

I ask only what each module needs, and you see what it does before it's switched on. I don't make channels or roles.
You need Manage Server."""),
		accent_colour=discord.Colour.purple()
	)
	actions = discord.ui.ActionRow()

	def __init__(self) :
		super().__init__(timeout=None)
		links = [("Dashboard", os.getenv("DASHBOARD_URL")), ("Documentation", DOCS_URL)]
		support_server = ServerTransactions().get(int(os.getenv("GUILD") or 0))
		if support_server is not None :
			links.append(("Support Server", support_server.invite))
		self.add_item(discord.ui.ActionRow(*(discord.ui.Button(label=label, style=discord.ButtonStyle.link, url=url)
		                                     for label, url in links if url)))

	@actions.button(label="Set up with a preset", style=discord.ButtonStyle.primary, custom_id="onboarding_automatic_setup")
	async def onboarding_automatic_setup(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await open_setup(interaction)

	@actions.button(label="Choose modules", style=discord.ButtonStyle.primary, custom_id="onboarding_manual_setup")
	async def onboarding_manual_setup(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await open_setup(interaction)
