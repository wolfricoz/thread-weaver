import json
import logging
import os

import discord

from classes.tickets import TranscriptSettings
from database.transactions.ServerTransactions import ServerTransactions
from project.data import BOT_NAME, CACHE, DOCS_URL
from views.select.CommandSelect import CommandSelect

# Only shown once transcripts are approved (classes/gdpr/Pending.py).
TRANSCRIPTS = "To store a copy of closed tickets, use `/ticket transcripts on`.\n"


class HelpLayout(discord.ui.LayoutView) :
	"""The help screen: a short guide, and every command's documentation behind a menu."""
	content = (
		f"## {BOT_NAME} Configuration Guide\n\n"
		f"Welcome to {BOT_NAME}! This guide will walk you through setting up the bot on your server.\n\n"
		"### Setup\n"
		"Run `/setup`: pick what you want, and the bot asks for what it needs. You can do the same on the dashboard.\n"
		"By hand: `/modules switch`, then `/forum add`, `/config channels` and `/config roles`.\n"
		"The server owner can pick who is staff with `/staff group`.\n"
		"For server logs, switch on the Logging module with `/modules switch`, then use `/logging channel`.\n"
		"Save embeds with `/embed`; the Automation module adds `/autoresponder` and `/tag`.\n"
		"To let members pick roles, switch on the Roles module, then use `/rolepanel create`.\n"
		"The Safety module has `/antinuke`, `/raid`, `/panic`, `/snapshot` to bring back deleted channels, and `/permissions` "
		"to change channel permissions in bulk.\n"
		"Moderation: `/warn`, `/timeout`, `/kick`, `/note`, `/history`, `/case`, `/escalation`, `/standing` and `/purge`, once its module is on.\n"
		"The Engagement module has `/counting`, `/suggestion` and `/starboard`.\n"
		"The Utility module has `/lock`, `/schedule lock`, `/sticky`, `/afk`, `/userinfo`, `/serverinfo`, `/avatar` and `/roleinfo`.\n"
		"The Automod module checks every message, also in your forums: make rules with `/automod rule add`.\n"
		"The Boosts module has `/boost setup`: extra roles and a thank-you for boosters, and `/boostrole` to pick one.\n"
		"The Analytics module has `/digest channel`: last week's numbers, every Monday.\n"
		"The Feeds module has `/feed`: post what's new on websites, Bluesky and Twitch.\n"
		"The Tickets module has `/ticket` for tickets in threads, and `/modmail` so members can DM your staff.\n"
		f"{TRANSCRIPTS if TranscriptSettings.available() else ''}"
		"The Networks module has `/network`: share roles and announcements between the servers you own (premium).\n"
		"Something not working? `/config permissioncheck` shows what I need and how to fix it.\n"
		"Staff can ask for powerful permissions for a short time with `/staffmode`, in the Safety module.\n"
		"With `/gdpr`, members see their own data and can have it deleted. Moderation records stay for a while.\n\n"
		"### Forum posts\n"
		"Every new post gets a message with buttons for its author: mark it solved, close it, rename it or hand it over. "
		"Optional, per forum:\n"
		"*   `/forum solved`: the Solved tag, and locking solved posts\n"
		"*   `/forum template`: a form for new posts\n"
		"*   `/forum tagrule`: required, forbidden and automatic tags, and tag alerts\n"
		"*   `/forum nudge`: ask about quiet posts, then close them\n"
		"*   `/keepalive`: keep threads from being archived\n"
		"*   Premium: `/forum sla` for posts without a staff reply, and `/promote`\n\n"
		"### Permissions\n"
		"In your forums, the bot needs:\n"
		"*   **View Channel**, **Send Messages** and **Send Messages in Threads**: to read and answer posts.\n"
		"*   **Manage Threads**: to tag, lock, archive and clean up posts.\n"
		"*   **Pin Messages**: to pin the answers to a form.\n\n"
		"Pick a command below to read what it does."
	)

	commands = []

	def __init__(self, content=None) :
		super().__init__(timeout=900)
		self.commands = []
		self.command_docs = {}
		if content :
			self.content = content
		self.reason = None
		self.interaction = None
		self.current_page = 0

		# Define components
		self.container = discord.ui.Container(
			discord.ui.TextDisplay(content=self.content),
			discord.ui.Separator(visible=True),
			accent_colour=discord.Colour.purple()
		)

		self.links = discord.ui.ActionRow()
		if os.getenv("DASHBOARD_URL") :
			self.links.add_item(
				discord.ui.Button(label="Dashboard Setup", style=discord.ButtonStyle.link, url=os.getenv("DASHBOARD_URL")))
		self.links.add_item(discord.ui.Button(label="Documentation", style=discord.ButtonStyle.link,
		                                      url=DOCS_URL))
		support_server = ServerTransactions().get(int(os.getenv("GUILD") or 0))
		if support_server is not None and support_server.invite :
			self.links.add_item(
				discord.ui.Button(label="Support Server", style=discord.ButtonStyle.link, url=support_server.invite))

		self.selectrow = discord.ui.ActionRow()
		self.buttonrow = discord.ui.ActionRow()

		# Add components to the view
		self.add_item(self.container)
		self.add_item(self.links)
		self.add_item(self.selectrow)

		self.reasons = []
		try :
			with open(CACHE, "r", encoding="utf-8") as cachefile :
				self.command_docs = json.load(cachefile)
		except (FileNotFoundError, json.JSONDecodeError) :
			self.command_docs = {"No Commands Found" : "The command documentation cache is missing or corrupted."}

		for command, description in self.command_docs.items() :
			self.reasons.append(discord.SelectOption(label=command, description=description[:100]))

		self.items_per_page = 25
		self.total_pages = (len(self.reasons) + self.items_per_page - 1) // self.items_per_page

		if self.total_pages > 1 :  # Discord refuses an empty row
			self.add_item(self.buttonrow)
		self._update_page()

	def _update_page(self) :
		logging.info(f"Updating page: {self.current_page}")
		# Clear the rows
		self.selectrow.clear_items()
		self.buttonrow.clear_items()

		# Calculate slice for current page
		start = self.current_page * self.items_per_page
		end = start + self.items_per_page
		page_reasons = self.reasons[start :end]

		# Add select menu to its own row
		select = CommandSelect(page_reasons, self)
		self.selectrow.add_item(select)

		# logging.info(f"Total pages: {self.total_pages}, Current page: {self.current_page}")

		if self.total_pages > 1 :
			# Previous button
			prev_button = discord.ui.Button(
				label="◀ Previous",
				style=discord.ButtonStyle.primary,
				disabled=(self.current_page == 0)
			)
			prev_button.callback = self._previous_page
			self.buttonrow.add_item(prev_button)

			# Page indicator
			page_button = discord.ui.Button(
				label=f"Page {self.current_page + 1}/{self.total_pages}",
				style=discord.ButtonStyle.secondary,
				disabled=True
			)
			self.buttonrow.add_item(page_button)

			# Next button
			next_button = discord.ui.Button(
				label="Next ▶",
				style=discord.ButtonStyle.primary,
				disabled=(self.current_page >= self.total_pages - 1)
			)
			next_button.callback = self._next_page
			self.buttonrow.add_item(next_button)

	async def _previous_page(self, interaction: discord.Interaction) :
		self.current_page = max(0, self.current_page - 1)
		self._update_page()
		await interaction.response.edit_message(view=self)

	async def _next_page(self, interaction: discord.Interaction) :
		self.current_page = min(self.total_pages - 1, self.current_page + 1)
		self._update_page()
		await interaction.response.edit_message(view=self)
